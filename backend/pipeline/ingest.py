from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from backend.config import Settings
from backend.models import ClaimCandidate, EmailArtifact, EvidenceRef, IngestionStats
from backend.pipeline.dedup import ArtifactDeduplicator, canonical_topic_key, canonicalize_person, utc_now_iso
from backend.pipeline.extractor import StructuredExtractor
from backend.pipeline.graph_store import Neo4jGraphStore
from backend.pipeline.parser import EnronEmailParser
from backend.utils.hashing import stable_id
from backend.utils.paths import ensure_parent_dir
from backend.utils.text import compact_whitespace


def _normalize_claim_text(text: str) -> str:
    return compact_whitespace(text.lower())


ProgressCallback = Callable[[dict[str, Any]], None]


class IngestionPipeline:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.parser = EnronEmailParser(settings.dataset_root)
        self.dedup = ArtifactDeduplicator()
        self.extractor = StructuredExtractor(settings)
        self.graph = Neo4jGraphStore(settings)

    def close(self) -> None:
        self.graph.close()

    @property
    def checkpoint_path(self) -> Path:
        return Path(self.settings.checkpoint_path)

    @property
    def merge_ledger_path(self) -> Path:
        return Path(self.settings.merge_ledger_path)

    def _load_checkpoint(self) -> dict[str, Any]:
        if not self.checkpoint_path.exists():
            return {}
        try:
            return json.loads(self.checkpoint_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_checkpoint(self, payload: dict[str, Any]) -> None:
        ensure_parent_dir(str(self.checkpoint_path))
        self.checkpoint_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def _append_merge_ledger(self, payload: dict[str, Any]) -> None:
        ensure_parent_dir(str(self.merge_ledger_path))
        with self.merge_ledger_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(payload) + "\n")

    @staticmethod
    def _build_evidence(artifact: EmailArtifact, claim_key: str, excerpt: str) -> EvidenceRef:
        start = artifact.body_text.find(excerpt) if excerpt else -1
        char_start = start if start >= 0 else None
        char_end = (start + len(excerpt)) if start >= 0 else None
        evidence_seed = f"{artifact.message_uid}|{claim_key}|{excerpt[:160]}"
        return EvidenceRef(
            evidence_id=stable_id("ev", evidence_seed, length=24),
            message_uid=artifact.message_uid,
            source_path=artifact.source_path,
            excerpt=excerpt[:300],
            char_start=char_start,
            char_end=char_end,
            captured_at=utc_now_iso(),
        )

    def _communication_claims(
        self,
        artifact: EmailArtifact,
        sender_person_id: str | None,
        recipient_person_ids: dict[str, str],
    ) -> list[ClaimCandidate]:
        claims: list[ClaimCandidate] = []
        if not sender_person_id:
            return claims

        for recipient_email, recipient_person_id in recipient_person_ids.items():
            claim_key = stable_id(
                "claim",
                f"comm|{sender_person_id}|{recipient_person_id}|{artifact.normalized_subject}",
                length=24,
            )
            claim_text = (
                f"Sender {artifact.sender_email or artifact.sender_name or sender_person_id} "
                f"communicated with {recipient_email} about '{artifact.subject}'."
            )
            excerpt = (artifact.subject + "\n" + artifact.body_text[:220]).strip()[:220]
            claims.append(
                ClaimCandidate(
                    claim_id=claim_key,
                    claim_key=claim_key,
                    claim_type="COMMUNICATED_WITH",
                    claim_text=claim_text,
                    confidence=0.65,
                    subject_person_id=sender_person_id,
                    object_person_id=recipient_person_id,
                    valid_from=artifact.sent_at,
                    evidence=self._build_evidence(artifact, claim_key, excerpt),
                )
            )
        return claims

    def _topic_and_semantic_claims(
        self,
        artifact: EmailArtifact,
        sender_person_id: str | None,
    ) -> tuple[list[str], list[ClaimCandidate]]:
        output = self.extractor.extract(artifact)
        claims: list[ClaimCandidate] = []
        topic_keys: list[str] = []

        for topic in output.topics:
            topic_key = canonical_topic_key(topic.label)
            topic_keys.append(topic_key)
            claim_key = stable_id(
                "claim",
                f"topic|{sender_person_id or artifact.message_uid}|{topic_key}",
                length=24,
            )
            evidence_excerpt = topic.evidence_excerpt or artifact.subject[:220]
            claims.append(
                ClaimCandidate(
                    claim_id=claim_key,
                    claim_key=claim_key,
                    claim_type="MENTIONS_TOPIC",
                    claim_text=f"Message discusses topic '{topic.label}'.",
                    confidence=max(0.35, min(topic.confidence, 0.95)),
                    subject_person_id=sender_person_id,
                    topic_key=topic_key,
                    valid_from=artifact.sent_at,
                    evidence=self._build_evidence(artifact, claim_key, evidence_excerpt),
                )
            )

        fallback_topic_key = canonical_topic_key(artifact.normalized_subject or artifact.subject or "general")
        for item in output.actions:
            assignee_email = item.assignee_email or artifact.sender_email
            assignee = canonicalize_person(assignee_email, None)
            assignee_id = assignee.person_id if assignee else sender_person_id
            action_topic = topic_keys[0] if topic_keys else fallback_topic_key
            normalized_action = _normalize_claim_text(item.action_text)
            claim_key = stable_id("claim", f"action|{assignee_id}|{action_topic}|{normalized_action}", length=24)
            claims.append(
                ClaimCandidate(
                    claim_id=claim_key,
                    claim_key=claim_key,
                    claim_type="ACTION_ITEM",
                    claim_text=item.action_text,
                    confidence=max(0.35, min(item.confidence, 0.95)),
                    subject_person_id=assignee_id,
                    topic_key=action_topic,
                    valid_from=artifact.sent_at,
                    is_current=True,
                    evidence=self._build_evidence(artifact, claim_key, item.evidence_excerpt or item.action_text[:220]),
                )
            )

        for item in output.decisions:
            decision_topic = topic_keys[0] if topic_keys else fallback_topic_key
            normalized_decision = _normalize_claim_text(item.decision_text)
            claim_key = stable_id("claim", f"decision|{decision_topic}|{normalized_decision}", length=24)
            lowered_status = item.status.strip().lower()
            is_current = lowered_status not in {"reversed", "obsolete", "historical"}
            claims.append(
                ClaimCandidate(
                    claim_id=claim_key,
                    claim_key=claim_key,
                    claim_type="DECISION",
                    claim_text=item.decision_text,
                    confidence=max(0.35, min(item.confidence, 0.95)),
                    subject_person_id=sender_person_id,
                    topic_key=decision_topic,
                    valid_from=artifact.sent_at,
                    is_current=is_current,
                    evidence=self._build_evidence(
                        artifact,
                        claim_key,
                        item.evidence_excerpt or item.decision_text[:220],
                    ),
                )
            )

        return topic_keys, claims

    def _upsert_people(self, artifact: EmailArtifact) -> tuple[str | None, dict[str, str], int]:
        people_upserted = 0

        sender = canonicalize_person(artifact.sender_email, artifact.sender_name)
        sender_id = None
        if sender:
            sender_id = sender.person_id
            self.graph.upsert_person(sender)
            self.graph.link_message_person(artifact.message_uid, sender.person_id, "SENT")
            people_upserted += 1

        recipient_ids: dict[str, str] = {}
        for role, emails in (("TO", artifact.to_emails), ("CC", artifact.cc_emails), ("BCC", artifact.bcc_emails)):
            for email in emails:
                person = canonicalize_person(email, None)
                if not person:
                    continue
                self.graph.upsert_person(person)
                self.graph.link_message_person(artifact.message_uid, person.person_id, role)
                recipient_ids[email] = person.person_id
                people_upserted += 1

        return sender_id, recipient_ids, people_upserted

    def run(
        self,
        limit: int | None = None,
        start_index: int = 0,
        resume: bool = True,
        progress_callback: ProgressCallback | None = None,
        total_files: int | None = None,
    ) -> dict[str, Any]:
        if limit is None:
            effective_limit = self.settings.default_ingest_limit
        elif limit <= 0:
            effective_limit = None
        else:
            effective_limit = limit
        stats = IngestionStats()
        self.graph.ensure_schema()

        checkpoint = self._load_checkpoint() if resume else {}
        if checkpoint and checkpoint.get("last_index", -1) >= start_index:
            start_index = checkpoint["last_index"] + 1

        processed = 0
        run_started_at = datetime.now(tz=timezone.utc).isoformat()
        last_file_index = start_index - 1

        def emit_progress(stage: str) -> None:
            if progress_callback is None:
                return
            progress_callback(
                {
                    "stage": stage,
                    "run_started_at": run_started_at,
                    "start_index": start_index,
                    "file_index": last_file_index,
                    "effective_limit": effective_limit,
                    "total_files": total_files,
                    "processed": processed,
                    "stats": asdict(stats),
                }
            )

        emit_progress("start")

        for file_index, (rel_path, abs_path) in enumerate(self.parser.iter_email_paths()):
            if file_index < start_index:
                continue
            if effective_limit is not None and processed >= effective_limit:
                break
            last_file_index = file_index

            stats.scanned += 1
            artifact = self.parser.parse_email(rel_path=rel_path, abs_path=abs_path)
            if artifact is None:
                stats.skipped += 1
                emit_progress("update")
                continue

            stats.parsed += 1
            dedup = self.dedup.evaluate(artifact)

            self.graph.upsert_message(artifact, dedup)
            stats.inserted_messages += 1

            if dedup.is_duplicate:
                stats.duplicate_messages += 1
                if dedup.merge_type == "exact":
                    stats.exact_duplicates += 1
                elif dedup.merge_type == "near":
                    stats.near_duplicates += 1
                self._append_merge_ledger(
                    {
                        "merge_id": dedup.merge_id,
                        "merge_scope": "artifact",
                        "merge_type": dedup.merge_type,
                        "message_uid": dedup.message_uid,
                        "canonical_message_uid": dedup.canonical_message_uid,
                        "reason": dedup.reason,
                        "score": dedup.score,
                        "created_at": utc_now_iso(),
                    }
                )

            sender_id, recipient_person_ids, people_count = self._upsert_people(artifact)
            stats.people_upserted += people_count

            if dedup.is_duplicate and self.settings.skip_duplicate_extraction:
                processed += 1
                emit_progress("update")
                continue

            try:
                communication_claims = self._communication_claims(artifact, sender_id, recipient_person_ids)
                topic_keys, semantic_claims = self._topic_and_semantic_claims(artifact, sender_id)
                stats.extraction_calls += 1
            except Exception:
                stats.extraction_failures += 1
                communication_claims = self._communication_claims(artifact, sender_id, recipient_person_ids)
                topic_keys = []
                semantic_claims = []

            for topic_key in topic_keys:
                # Topic label is available in extracted claims; if not, fallback to normalized subject.
                label = artifact.normalized_subject or artifact.subject or "general"
                self.graph.upsert_topic(topic_key=topic_key, label=label)
                stats.topics_upserted += 1

            for claim in communication_claims + semantic_claims:
                self.graph.upsert_claim(claim, message_uid=artifact.message_uid)
                stats.claims_upserted += 1

            processed += 1
            emit_progress("update")

            if processed % 100 == 0:
                self._save_checkpoint(
                    {
                        "run_started_at": run_started_at,
                        "last_index": file_index,
                        "processed": processed,
                        "stats": asdict(stats),
                        "updated_at": utc_now_iso(),
                    }
                )

        self._save_checkpoint(
            {
                "run_started_at": run_started_at,
                "last_index": start_index + max(0, processed - 1),
                "processed": processed,
                "stats": asdict(stats),
                "completed_at": utc_now_iso(),
            }
        )
        out = {
            "run_started_at": run_started_at,
            "processed": processed,
            "start_index": start_index,
            "limit": effective_limit,
            "stats": asdict(stats),
        }
        if progress_callback is not None:
            progress_callback(
                {
                    "stage": "done",
                    "run_started_at": run_started_at,
                    "start_index": start_index,
                    "file_index": last_file_index,
                    "effective_limit": effective_limit,
                    "total_files": total_files,
                    "processed": processed,
                    "stats": out["stats"],
                    "result": out,
                }
            )
        return out
