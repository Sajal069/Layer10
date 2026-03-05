from __future__ import annotations

import re
from email.header import decode_header, make_header


REPLY_PREFIX_RE = re.compile(r"^(re|fwd|fw)\s*:\s*", flags=re.IGNORECASE)
MULTISPACE_RE = re.compile(r"\s+")

STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "have",
    "will",
    "your",
    "about",
    "subject",
    "there",
    "they",
    "into",
    "been",
    "were",
    "what",
    "when",
    "where",
    "which",
    "while",
    "would",
    "could",
    "should",
}


def decode_mime_header(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def normalize_email(email: str | None) -> str | None:
    if not email:
        return None
    cleaned = email.strip().strip("<>").lower()
    return cleaned or None


def normalize_subject(subject: str) -> str:
    out = decode_mime_header(subject).strip()
    while True:
        new_out = REPLY_PREFIX_RE.sub("", out).strip()
        if new_out == out:
            break
        out = new_out
    out = MULTISPACE_RE.sub(" ", out)
    return out.lower()


def compact_whitespace(text: str) -> str:
    return MULTISPACE_RE.sub(" ", text).strip()


def strip_quoted_lines(text: str) -> str:
    lines = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        lower = line.lower()
        if not line:
            lines.append("")
            continue
        if line.startswith(">"):
            continue
        if lower.startswith(("from:", "sent:", "to:", "cc:", "bcc:", "subject:")):
            continue
        lines.append(raw_line)
    return "\n".join(lines)


def extract_keywords(subject: str, body: str, limit: int = 8) -> list[str]:
    candidates = re.findall(r"[A-Za-z][A-Za-z0-9_/-]{2,}", f"{subject} {body[:5000]}")
    ranked: list[str] = []
    seen: set[str] = set()
    for token in candidates:
        normalized = token.lower()
        if normalized in STOPWORDS or normalized.isdigit():
            continue
        if normalized in seen:
            continue
        seen.add(normalized)
        ranked.append(normalized)
        if len(ranked) >= limit:
            break
    return ranked


def find_excerpt_offset(body: str, excerpt: str) -> tuple[int | None, int | None]:
    if not excerpt:
        return None, None
    idx = body.find(excerpt)
    if idx >= 0:
        return idx, idx + len(excerpt)
    low_body = body.lower()
    low_excerpt = excerpt.lower()
    idx = low_body.find(low_excerpt)
    if idx >= 0:
        return idx, idx + len(excerpt)
    return None, None
