from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


def _env_bool(key: str, default: bool) -> bool:
    raw = os.getenv(key)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(key: str, default: float) -> float:
    raw = os.getenv(key)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(key: str, default: int) -> int:
    raw = os.getenv(key)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    dataset_root: str
    neo4j_uri: str
    neo4j_user: str
    neo4j_password: str
    neo4j_database: str
    llm_backend: str
    llm_model: str
    llm_temperature: float
    default_ingest_limit: int
    skip_duplicate_extraction: bool
    extraction_cache_dir: str
    checkpoint_path: str
    merge_ledger_path: str
    flask_host: str
    flask_port: int
    cors_origins: list[str]
    schema_version: str = "v1.0.0"
    extraction_version: str = "extractor-v1.0.0"


def load_settings() -> Settings:
    load_dotenv()
    origins = os.getenv("CORS_ORIGINS", "http://localhost:3000")
    return Settings(
        dataset_root=os.getenv("DATASET_ROOT", "enron_mail_20150507/maildir"),
        neo4j_uri=os.getenv("NEO4J_URI", "bolt://localhost:7687"),
        neo4j_user=os.getenv("NEO4J_USER", "neo4j"),
        neo4j_password=os.getenv("NEO4J_PASSWORD", "neo4j"),
        neo4j_database=os.getenv("NEO4J_DATABASE", "neo4j"),
        llm_backend=os.getenv("LLM_BACKEND", "ollama"),
        llm_model=os.getenv("LLM_MODEL", "llama3.1:8b"),
        llm_temperature=_env_float("LLM_TEMPERATURE", 0.0),
        default_ingest_limit=_env_int("DEFAULT_INGEST_LIMIT", 2000),
        skip_duplicate_extraction=_env_bool("SKIP_DUPLICATE_EXTRACTION", True),
        extraction_cache_dir=os.getenv("EXTRACTION_CACHE_DIR", "artifacts/extractions"),
        checkpoint_path=os.getenv("CHECKPOINT_PATH", "artifacts/checkpoints/ingest_state.json"),
        merge_ledger_path=os.getenv("MERGE_LEDGER_PATH", "artifacts/merge_ledger.jsonl"),
        flask_host=os.getenv("FLASK_HOST", "0.0.0.0"),
        flask_port=_env_int("FLASK_PORT", 8000),
        cors_origins=[item.strip() for item in origins.split(",") if item.strip()],
    )

