from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal


@dataclass
class PersonRef:
    person_id: str
    canonical_email: str | None
    display_name: str | None
    aliases: list[str] = field(default_factory=list)
    source: str = "email_header"


@dataclass
class EvidenceRef:
    evidence_id: str
    message_uid: str
    source_path: str
    excerpt: str
    char_start: int | None
    char_end: int | None
    captured_at: str


@dataclass
class EmailArtifact:
    message_uid: str
    source_path: str
    mailbox: str
    message_id: str | None
    subject: str
    sent_at: datetime | None
    sender_email: str | None
    sender_name: str | None
    to_emails: list[str]
    cc_emails: list[str]
    bcc_emails: list[str]
    body_text: str
    raw_sha256: str
    body_sha256: str
    normalized_subject: str


@dataclass
class ArtifactDedupDecision:
    merge_id: str
    message_uid: str
    canonical_message_uid: str
    merge_type: Literal["self", "exact", "near"]
    reason: str
    score: float
    is_duplicate: bool


@dataclass
class ClaimCandidate:
    claim_id: str
    claim_key: str
    claim_type: Literal["COMMUNICATED_WITH", "MENTIONS_TOPIC", "ACTION_ITEM", "DECISION"]
    claim_text: str
    confidence: float
    subject_person_id: str | None = None
    object_person_id: str | None = None
    topic_key: str | None = None
    polarity: Literal["asserted", "negated"] = "asserted"
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    is_current: bool = True
    evidence: EvidenceRef | None = None


@dataclass
class IngestionStats:
    scanned: int = 0
    parsed: int = 0
    inserted_messages: int = 0
    duplicate_messages: int = 0
    exact_duplicates: int = 0
    near_duplicates: int = 0
    extraction_calls: int = 0
    extraction_failures: int = 0
    claims_upserted: int = 0
    people_upserted: int = 0
    topics_upserted: int = 0
    skipped: int = 0


@dataclass
class ContextPackItem:
    rank: int
    claim_id: str | None
    claim_type: str | None
    score: float
    claim_text: str | None
    evidence_excerpt: str
    message_uid: str
    source_path: str
    sent_at: str | None
    confidence: float | None
    citation: str

