from __future__ import annotations

import os
from datetime import datetime
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime
from typing import Iterator

from backend.models import EmailArtifact
from backend.utils.hashing import sha256_hex, stable_id
from backend.utils.paths import to_absolute_preserve, to_long_path
from backend.utils.text import compact_whitespace, decode_mime_header, normalize_email, normalize_subject


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return parsedate_to_datetime(value)
    except Exception:
        return None


def _decode_payload(payload: bytes | None, charset: str | None) -> str:
    if payload is None:
        return ""
    if charset:
        try:
            return payload.decode(charset, errors="ignore")
        except Exception:
            pass
    try:
        return payload.decode("utf-8", errors="ignore")
    except Exception:
        return payload.decode("latin1", errors="ignore")


class EnronEmailParser:
    def __init__(self, dataset_root: str):
        self.dataset_root = to_absolute_preserve(dataset_root)

    def count_email_paths(self) -> int:
        root = self.dataset_root
        if not os.path.isdir(root):
            raise FileNotFoundError(f"Dataset root not found: {root}")
        count = 0
        for _, _, filenames in os.walk(root):
            count += len(filenames)
        return count

    def iter_email_paths(self) -> Iterator[tuple[str, str]]:
        """Yield (relative_path, absolute_path) for every email file in the corpus."""
        root = self.dataset_root
        if not os.path.isdir(root):
            raise FileNotFoundError(f"Dataset root not found: {root}")

        root_with_sep = root + ("" if root.endswith(("/", "\\")) else os.sep)
        for dirpath, _, filenames in os.walk(root):
            filenames.sort()
            for filename in filenames:
                abs_path = os.path.join(dirpath, filename)
                if abs_path.startswith(root_with_sep):
                    rel_path = abs_path[len(root_with_sep) :]
                else:
                    rel_path = abs_path
                rel_path = rel_path.replace("\\", "/")
                yield rel_path, abs_path

    def _read_raw(self, abs_path: str) -> bytes:
        open_path = to_long_path(abs_path) if os.name == "nt" else abs_path
        with open(open_path, "rb") as f:
            return f.read()

    @staticmethod
    def _extract_body(message) -> str:
        if message.is_multipart():
            chunks: list[str] = []
            for part in message.walk():
                content_type = part.get_content_type()
                content_disposition = (part.get("Content-Disposition") or "").lower()
                if "attachment" in content_disposition:
                    continue
                if content_type != "text/plain":
                    continue
                payload = part.get_payload(decode=True)
                charset = part.get_content_charset()
                chunk = _decode_payload(payload, charset)
                if chunk:
                    chunks.append(chunk)
            return "\n".join(chunks).strip()
        payload = message.get_payload(decode=True)
        charset = message.get_content_charset()
        return _decode_payload(payload, charset).strip()

    @staticmethod
    def _parse_addresses(raw_value: str | None) -> list[str]:
        if not raw_value:
            return []
        parsed = getaddresses([raw_value])
        out: list[str] = []
        for _, email in parsed:
            normalized = normalize_email(email)
            if normalized:
                out.append(normalized)
        # Preserve order while removing duplicates
        seen: set[str] = set()
        deduped: list[str] = []
        for email in out:
            if email in seen:
                continue
            seen.add(email)
            deduped.append(email)
        return deduped

    def parse_email(self, rel_path: str, abs_path: str) -> EmailArtifact | None:
        try:
            raw = self._read_raw(abs_path)
        except Exception:
            return None

        try:
            message = BytesParser(policy=policy.default).parsebytes(raw)
        except Exception:
            return None

        body_text = self._extract_body(message)
        if not body_text:
            return None

        from_parsed = getaddresses([message.get("From", "")])
        sender_name = from_parsed[0][0].strip() if from_parsed else None
        sender_email = normalize_email(from_parsed[0][1] if from_parsed else None)

        raw_subject = decode_mime_header(message.get("Subject", "")).strip()
        normalized_subject = normalize_subject(raw_subject)
        message_id = message.get("Message-ID")
        sent_at = _parse_datetime(message.get("Date"))
        mailbox = rel_path.split("/", 1)[0] if "/" in rel_path else rel_path

        raw_sha = sha256_hex(raw)
        body_sha = sha256_hex(compact_whitespace(body_text))
        uid_seed = f"{rel_path}|{message_id or ''}|{raw_sha}"
        message_uid = stable_id("msg", uid_seed, length=24)

        return EmailArtifact(
            message_uid=message_uid,
            source_path=rel_path,
            mailbox=mailbox,
            message_id=message_id.strip() if isinstance(message_id, str) else None,
            subject=raw_subject,
            sent_at=sent_at,
            sender_email=sender_email,
            sender_name=sender_name or None,
            to_emails=self._parse_addresses(message.get("To")),
            cc_emails=self._parse_addresses(message.get("Cc")),
            bcc_emails=self._parse_addresses(message.get("Bcc")),
            body_text=body_text,
            raw_sha256=raw_sha,
            body_sha256=body_sha,
            normalized_subject=normalized_subject,
        )
