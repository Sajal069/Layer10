from __future__ import annotations

import hashlib
import uuid


def sha256_hex(value: bytes | str) -> str:
    if isinstance(value, str):
        payload = value.encode("utf-8", errors="ignore")
    else:
        payload = value
    return hashlib.sha256(payload).hexdigest()


def sha1_hex(value: str) -> str:
    return hashlib.sha1(value.encode("utf-8", errors="ignore")).hexdigest()


def stable_id(prefix: str, key: str, length: int = 16) -> str:
    digest = sha1_hex(key)[:length]
    return f"{prefix}_{digest}"


def new_merge_id() -> str:
    return f"merge_{uuid.uuid4().hex}"


def hamming_distance(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def simhash(text: str, bits: int = 64) -> int:
    if not text.strip():
        return 0
    weights = [0] * bits
    tokens = text.split()
    for token in tokens:
        digest = hashlib.md5(token.encode("utf-8", errors="ignore")).digest()
        value = int.from_bytes(digest[: bits // 8], byteorder="big", signed=False)
        for i in range(bits):
            mask = 1 << i
            weights[i] += 1 if value & mask else -1
    out = 0
    for i, weight in enumerate(weights):
        if weight > 0:
            out |= 1 << i
    return out

