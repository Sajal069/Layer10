from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from backend.config import Settings
from backend.models import EmailArtifact
from backend.utils.paths import ensure_parent_dir
from backend.utils.text import extract_keywords, find_excerpt_offset


ACTION_RE = re.compile(
    r"\b(action(?:\s+item)?|todo|to do|please|need to|will handle|follow up|next step)\b",
    flags=re.IGNORECASE,
)
DECISION_RE = re.compile(
    r"\b(decided|approved|rejected|agreed|we will|moving forward|final decision)\b",
    flags=re.IGNORECASE,
)


class TopicExtraction(BaseModel):
    label: str
    evidence_excerpt: str = ""
    confidence: float = 0.6


class ActionExtraction(BaseModel):
    action_text: str
    assignee_email: str | None = None
    evidence_excerpt: str = ""
    confidence: float = 0.55


class DecisionExtraction(BaseModel):
    decision_text: str
    status: str = "current"
    evidence_excerpt: str = ""
    confidence: float = 0.58


class ExtractionOutput(BaseModel):
    topics: list[TopicExtraction] = Field(default_factory=list)
    actions: list[ActionExtraction] = Field(default_factory=list)
    decisions: list[DecisionExtraction] = Field(default_factory=list)


class StructuredExtractor:
    """
    LangChain-first extractor with deterministic fallback.
    Caches extraction output per message_uid for reproducibility and speed.
    """

    def __init__(self, settings: Settings):
        self.settings = settings
        self.cache_dir = Path(settings.extraction_cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._chain = self._build_chain()

    def _build_chain(self):
        backend = self.settings.llm_backend.strip().lower()
        if backend in {"", "none", "disabled"}:
            return None

        try:
            from langchain_core.prompts import ChatPromptTemplate
        except Exception:
            return None

        llm = None
        try:
            if backend == "ollama":
                from langchain_ollama import ChatOllama

                llm = ChatOllama(model=self.settings.llm_model, temperature=self.settings.llm_temperature)
            elif backend == "openai":
                from langchain_openai import ChatOpenAI

                llm = ChatOpenAI(model=self.settings.llm_model, temperature=self.settings.llm_temperature)
        except Exception:
            llm = None

        if llm is None:
            return None

        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    "You extract grounded memory facts from enterprise email.\n"
                    "Return only compact structured data and keep confidence conservative.\n"
                    "Every evidence_excerpt must be a direct substring from the email body.",
                ),
                (
                    "human",
                    "Extraction schema:\n"
                    "- topics: broad subject areas.\n"
                    "- actions: concrete task statements with optional assignee_email.\n"
                    "- decisions: explicit decisions or state transitions.\n\n"
                    "Subject: {subject}\n"
                    "From: {sender}\n"
                    "To: {to_list}\n"
                    "Date: {date}\n"
                    "Body:\n{body}",
                ),
            ]
        )

        try:
            return prompt | llm.with_structured_output(ExtractionOutput)
        except Exception:
            # Fallback for models that do not support native structured output.
            try:
                from langchain_core.output_parsers import PydanticOutputParser

                parser = PydanticOutputParser(pydantic_object=ExtractionOutput)
                text_prompt = ChatPromptTemplate.from_messages(
                    [
                        ("system", "Return JSON only.\n{format_instructions}"),
                        (
                            "human",
                            "Subject: {subject}\nFrom: {sender}\nTo: {to_list}\nDate: {date}\nBody:\n{body}",
                        ),
                    ]
                ).partial(format_instructions=parser.get_format_instructions())
                return text_prompt | llm | parser
            except Exception:
                return None

    def _cache_path(self, message_uid: str) -> Path:
        return self.cache_dir / f"{message_uid}.json"

    def _load_cache(self, message_uid: str) -> ExtractionOutput | None:
        path = self._cache_path(message_uid)
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            return ExtractionOutput.model_validate(payload)
        except Exception:
            return None

    def _save_cache(self, message_uid: str, output: ExtractionOutput) -> None:
        path = self._cache_path(message_uid)
        ensure_parent_dir(str(path))
        payload = output.model_dump()
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    @staticmethod
    def _best_excerpt(line: str, body: str, min_len: int = 20, max_len: int = 220) -> str:
        candidate = line.strip()
        if len(candidate) < min_len:
            return ""
        if len(candidate) > max_len:
            candidate = candidate[:max_len].rsplit(" ", 1)[0].strip()
        if candidate and candidate in body:
            return candidate
        return ""

    def _heuristic_extract(self, artifact: EmailArtifact) -> ExtractionOutput:
        body = artifact.body_text
        lines = [line.strip() for line in body.splitlines() if line.strip()]

        topics = [
            TopicExtraction(label=token, evidence_excerpt=artifact.subject[:200], confidence=0.45)
            for token in extract_keywords(artifact.subject, body, limit=6)
        ]

        actions: list[ActionExtraction] = []
        decisions: list[DecisionExtraction] = []
        for line in lines[:200]:
            if ACTION_RE.search(line):
                excerpt = self._best_excerpt(line, body)
                actions.append(
                    ActionExtraction(
                        action_text=line[:220],
                        assignee_email=artifact.sender_email,
                        evidence_excerpt=excerpt or line[:220],
                        confidence=0.5,
                    )
                )
            if DECISION_RE.search(line):
                excerpt = self._best_excerpt(line, body)
                decisions.append(
                    DecisionExtraction(
                        decision_text=line[:220],
                        status="current",
                        evidence_excerpt=excerpt or line[:220],
                        confidence=0.52,
                    )
                )
            if len(actions) >= 5 and len(decisions) >= 5:
                break

        return ExtractionOutput(topics=topics[:8], actions=actions[:8], decisions=decisions[:8])

    @staticmethod
    def _repair_grounding(output: ExtractionOutput, body: str) -> ExtractionOutput:
        fixed_topics: list[TopicExtraction] = []
        for item in output.topics:
            excerpt = item.evidence_excerpt.strip()
            if excerpt and excerpt in body:
                fixed_topics.append(item)
                continue
            # fallback: use first occurrence of topic label
            idx = body.lower().find(item.label.lower())
            if idx >= 0:
                repaired_excerpt = body[idx : min(len(body), idx + 180)].strip()
                fixed_topics.append(
                    TopicExtraction(label=item.label, evidence_excerpt=repaired_excerpt, confidence=min(item.confidence, 0.5))
                )
            else:
                fixed_topics.append(TopicExtraction(label=item.label, evidence_excerpt="", confidence=min(item.confidence, 0.4)))

        fixed_actions: list[ActionExtraction] = []
        for item in output.actions:
            excerpt = item.evidence_excerpt.strip()
            if excerpt and excerpt in body:
                fixed_actions.append(item)
                continue
            idx = body.lower().find(item.action_text.lower()[:80])
            repaired = body[idx : min(len(body), idx + 220)].strip() if idx >= 0 else ""
            fixed_actions.append(
                ActionExtraction(
                    action_text=item.action_text,
                    assignee_email=item.assignee_email,
                    evidence_excerpt=repaired,
                    confidence=min(item.confidence, 0.5),
                )
            )

        fixed_decisions: list[DecisionExtraction] = []
        for item in output.decisions:
            excerpt = item.evidence_excerpt.strip()
            if excerpt and excerpt in body:
                fixed_decisions.append(item)
                continue
            idx = body.lower().find(item.decision_text.lower()[:80])
            repaired = body[idx : min(len(body), idx + 220)].strip() if idx >= 0 else ""
            fixed_decisions.append(
                DecisionExtraction(
                    decision_text=item.decision_text,
                    status=item.status,
                    evidence_excerpt=repaired,
                    confidence=min(item.confidence, 0.5),
                )
            )

        return ExtractionOutput(topics=fixed_topics, actions=fixed_actions, decisions=fixed_decisions)

    def extract(self, artifact: EmailArtifact) -> ExtractionOutput:
        cached = self._load_cache(artifact.message_uid)
        if cached:
            return cached

        output: ExtractionOutput | None = None
        if self._chain is not None:
            try:
                result = self._chain.invoke(
                    {
                        "subject": artifact.subject,
                        "sender": artifact.sender_email or artifact.sender_name or "",
                        "to_list": ", ".join(artifact.to_emails),
                        "date": artifact.sent_at.isoformat() if artifact.sent_at else "",
                        "body": artifact.body_text[:12000],
                    }
                )
                if isinstance(result, ExtractionOutput):
                    output = result
                elif isinstance(result, dict):
                    output = ExtractionOutput.model_validate(result)
                else:
                    output = ExtractionOutput.model_validate(result.model_dump())
            except Exception:
                output = None

        if output is None:
            output = self._heuristic_extract(artifact)

        repaired = self._repair_grounding(output, artifact.body_text)
        self._save_cache(artifact.message_uid, repaired)
        return repaired

    @staticmethod
    def extraction_summary(output: ExtractionOutput) -> dict[str, Any]:
        return {
            "topics": len(output.topics),
            "actions": len(output.actions),
            "decisions": len(output.decisions),
        }

    @staticmethod
    def evidence_offsets(body: str, excerpt: str) -> tuple[int | None, int | None]:
        return find_excerpt_offset(body, excerpt)

