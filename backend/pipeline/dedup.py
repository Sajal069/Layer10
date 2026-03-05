from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone

from backend.models import ArtifactDedupDecision, EmailArtifact, PersonRef
from backend.utils.hashing import hamming_distance, new_merge_id, sha1_hex, simhash, stable_id
from backend.utils.text import compact_whitespace, normalize_email, strip_quoted_lines


@dataclass
class _NearSig:
    message_uid: str
    signature: int
    body_length: int


class ArtifactDeduplicator:
    """
    Multi-level artifact deduplication:
    1) Exact duplicates via message-id/raw hash/body hash.
    2) Near duplicates via SimHash on quote-stripped body.
    """

    def __init__(self, near_distance: int = 3):
        self.near_distance = near_distance
        self._exact_index: dict[str, str] = {}
        self._near_buckets: dict[int, list[_NearSig]] = defaultdict(list)

    @staticmethod
    def _exact_keys(artifact: EmailArtifact) -> list[str]:
        keys = [f"raw:{artifact.raw_sha256}", f"body:{artifact.body_sha256}"]
        if artifact.message_id:
            keys.append(f"message-id:{artifact.message_id.strip().lower()}")
        return keys

    @staticmethod
    def _normalized_for_near(artifact: EmailArtifact) -> str:
        body = strip_quoted_lines(artifact.body_text)
        return compact_whitespace(body.lower())

    @staticmethod
    def _bucket(signature: int) -> int:
        return signature >> 52  # 12-bit top bucket

    def evaluate(self, artifact: EmailArtifact) -> ArtifactDedupDecision:
        exact_keys = self._exact_keys(artifact)
        for key in exact_keys:
            canonical = self._exact_index.get(key)
            if canonical:
                return ArtifactDedupDecision(
                    merge_id=new_merge_id(),
                    message_uid=artifact.message_uid,
                    canonical_message_uid=canonical,
                    merge_type="exact",
                    reason=f"exact key match: {key}",
                    score=1.0,
                    is_duplicate=True,
                )

        normalized = self._normalized_for_near(artifact)
        signature = simhash(normalized)
        body_length = len(normalized)
        bucket = self._bucket(signature)

        near_candidates = self._near_buckets.get(bucket, [])
        for candidate in near_candidates:
            distance = hamming_distance(signature, candidate.signature)
            if distance > self.near_distance:
                continue
            # Small length guard so tiny snippets do not over-merge.
            length_ratio = min(body_length, candidate.body_length) / max(body_length, candidate.body_length, 1)
            if length_ratio < 0.6:
                continue
            similarity = max(0.0, 1.0 - distance / 64.0)
            return ArtifactDedupDecision(
                merge_id=new_merge_id(),
                message_uid=artifact.message_uid,
                canonical_message_uid=candidate.message_uid,
                merge_type="near",
                reason=f"simhash distance={distance}",
                score=similarity,
                is_duplicate=True,
            )

        # Register canonical artifact.
        for key in exact_keys:
            self._exact_index[key] = artifact.message_uid
        self._near_buckets[bucket].append(
            _NearSig(message_uid=artifact.message_uid, signature=signature, body_length=body_length)
        )

        return ArtifactDedupDecision(
            merge_id=new_merge_id(),
            message_uid=artifact.message_uid,
            canonical_message_uid=artifact.message_uid,
            merge_type="self",
            reason="canonical artifact",
            score=1.0,
            is_duplicate=False,
        )


def canonicalize_person(email: str | None, display_name: str | None = None) -> PersonRef | None:
    normalized_email = normalize_email(email)
    normalized_name = (display_name or "").strip() or None
    if not normalized_email and not normalized_name:
        return None

    if normalized_email:
        canonical_key = f"email:{normalized_email}"
        person_id = stable_id("person", canonical_key, length=20)
        aliases = [normalized_name] if normalized_name else []
        return PersonRef(
            person_id=person_id,
            canonical_email=normalized_email,
            display_name=normalized_name,
            aliases=aliases,
            source="header_email",
        )

    fallback_key = f"name:{normalized_name.lower()}"
    person_id = stable_id("person", fallback_key, length=20)
    return PersonRef(
        person_id=person_id,
        canonical_email=None,
        display_name=normalized_name,
        aliases=[],
        source="header_name_only",
    )


def canonical_topic_key(topic_label: str) -> str:
    cleaned = compact_whitespace(topic_label.lower())
    return stable_id("topic", sha1_hex(cleaned), length=20)


def utc_now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()

