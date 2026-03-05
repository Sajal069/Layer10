from __future__ import annotations

import re
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field

from backend.config import Settings
from backend.models import ContextPackItem
from backend.pipeline.graph_store import Neo4jGraphStore
from backend.utils.text import extract_keywords


class QueryPlan(BaseModel):
    keywords: list[str] = Field(default_factory=list)
    entity_hints: list[str] = Field(default_factory=list)
    ambiguity: str | None = None


class ContextRetriever:
    def __init__(self, settings: Settings, graph: Neo4jGraphStore):
        self.settings = settings
        self.graph = graph
        self._query_chain = self._build_query_chain()

    def _build_query_chain(self):
        backend = self.settings.llm_backend.strip().lower()
        if backend not in {"ollama", "openai"}:
            return None
        try:
            from langchain_core.prompts import ChatPromptTemplate
        except Exception:
            return None

        llm = None
        try:
            if backend == "ollama":
                from langchain_ollama import ChatOllama

                llm = ChatOllama(model=self.settings.llm_model, temperature=0)
            elif backend == "openai":
                from langchain_openai import ChatOpenAI

                llm = ChatOpenAI(model=self.settings.llm_model, temperature=0)
        except Exception:
            llm = None

        if llm is None:
            return None

        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    "You are a retrieval planner for an email memory graph.\n"
                    "Extract compact search terms and explicit entity hints.\n"
                    "If question is ambiguous, set ambiguity to one short sentence.",
                ),
                ("human", "{question}"),
            ]
        )

        try:
            return prompt | llm.with_structured_output(QueryPlan)
        except Exception:
            return None

    @staticmethod
    def _fallback_plan(question: str) -> QueryPlan:
        lowered = question.lower()
        emails = re.findall(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", lowered)
        keywords = extract_keywords(lowered, lowered, limit=10)
        hints = emails[:5]
        return QueryPlan(keywords=keywords, entity_hints=hints, ambiguity=None)

    def build_query_plan(self, question: str) -> QueryPlan:
        if self._query_chain is None:
            return self._fallback_plan(question)
        try:
            result = self._query_chain.invoke({"question": question})
            if isinstance(result, QueryPlan):
                return result
            if isinstance(result, dict):
                return QueryPlan.model_validate(result)
            return QueryPlan.model_validate(result.model_dump())
        except Exception:
            return self._fallback_plan(question)

    @staticmethod
    def _parse_datetime(value: Any) -> datetime | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00"))
            except Exception:
                return None
        return None

    @staticmethod
    def _rank_row(row: dict[str, Any]) -> float:
        score = float(row.get("score") or 0.0)
        confidence = float(row.get("confidence") or 0.0)
        sent_at = ContextRetriever._parse_datetime(row.get("sent_at"))
        recency_bonus = 0.0
        if sent_at:
            days_old = (datetime.now(tz=timezone.utc) - sent_at.astimezone(timezone.utc)).days
            recency_bonus = max(0.0, 0.3 - min(days_old / 3650.0, 0.3))
        return score + 0.7 * confidence + recency_bonus

    def retrieve(self, question: str, top_k: int = 10) -> dict[str, Any]:
        plan = self.build_query_plan(question)
        search_terms = [question]
        if plan.keywords:
            search_terms.append(" ".join(plan.keywords))
        for hint in plan.entity_hints:
            search_terms.append(hint)

        rows: list[dict[str, Any]] = []
        for term in search_terms[:4]:
            rows.extend(self.graph.search_context(term, top_k=max(top_k * 2, 12)))

        # Deduplicate by claim+message+excerpt and keep best score.
        best_rows: dict[str, dict[str, Any]] = {}
        for row in rows:
            key = "|".join(
                [
                    str(row.get("claim_id") or ""),
                    str(row.get("message_uid") or ""),
                    str(row.get("evidence_excerpt") or "")[:160],
                ]
            )
            row_score = self._rank_row(row)
            existing = best_rows.get(key)
            if not existing or row_score > existing["_rank_score"]:
                copied = dict(row)
                copied["_rank_score"] = row_score
                best_rows[key] = copied

        ranked = sorted(best_rows.values(), key=lambda item: item["_rank_score"], reverse=True)[:top_k]
        items: list[ContextPackItem] = []
        for idx, row in enumerate(ranked, start=1):
            source_path = row.get("source_path") or "unknown_source"
            message_uid = row.get("message_uid") or "unknown_message"
            claim_id = row.get("claim_id")
            citation = f"{source_path}#{message_uid}"
            items.append(
                ContextPackItem(
                    rank=idx,
                    claim_id=claim_id,
                    claim_type=row.get("claim_type"),
                    score=float(row.get("_rank_score", 0.0)),
                    claim_text=row.get("claim_text"),
                    evidence_excerpt=row.get("evidence_excerpt") or "",
                    message_uid=message_uid,
                    source_path=source_path,
                    sent_at=str(row.get("sent_at")) if row.get("sent_at") is not None else None,
                    confidence=float(row.get("confidence")) if row.get("confidence") is not None else None,
                    citation=citation,
                )
            )

        return {
            "question": question,
            "generated_at": datetime.now(tz=timezone.utc).isoformat(),
            "plan": plan.model_dump(),
            "count": len(items),
            "items": [asdict(item) for item in items],
            "grounding_policy": {
                "requires_evidence_excerpt": True,
                "includes_source_path": True,
                "includes_message_uid": True,
            },
        }

