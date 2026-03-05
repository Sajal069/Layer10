from __future__ import annotations

import argparse
import json

from backend.config import load_settings
from backend.pipeline.ingest import IngestionPipeline


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest Enron emails into Neo4j memory graph.")
    parser.add_argument("--limit", type=int, default=None, help="Max emails to ingest in this run.")
    parser.add_argument(
        "--no-limit",
        action="store_true",
        help="Process full corpus without a cap (overrides --limit and DEFAULT_INGEST_LIMIT).",
    )
    parser.add_argument("--start-index", type=int, default=0, help="Start index within corpus walk.")
    parser.add_argument("--no-resume", action="store_true", help="Ignore checkpoint and start fresh from --start-index.")
    args = parser.parse_args()

    run_limit = 0 if args.no_limit else args.limit
    settings = load_settings()
    pipeline = IngestionPipeline(settings)
    try:
        result = pipeline.run(limit=run_limit, start_index=args.start_index, resume=not args.no_resume)
        print(json.dumps(result, indent=2))
    finally:
        pipeline.close()


if __name__ == "__main__":
    main()
