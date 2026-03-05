from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any

from backend.config import load_settings
from backend.pipeline.ingest import IngestionPipeline


class ProgressRenderer:
    def __init__(self) -> None:
        self.start_time = time.perf_counter()
        self.last_render_time = 0.0
        self.last_line_len = 0
        self.done = False

    @staticmethod
    def _fmt_duration(seconds: float | None) -> str:
        if seconds is None or seconds < 0:
            return "--:--:--"
        total = int(seconds)
        h, rem = divmod(total, 3600)
        m, s = divmod(rem, 60)
        return f"{h:02d}:{m:02d}:{s:02d}"

    @staticmethod
    def _build_bar(ratio: float, width: int = 32) -> str:
        ratio = max(0.0, min(1.0, ratio))
        filled = int(width * ratio)
        return "#" * filled + "-" * (width - filled)

    def _write_line(self, line: str, force: bool = False) -> None:
        now = time.perf_counter()
        if not force and (now - self.last_render_time) < 0.12:
            return
        pad = " " * max(0, self.last_line_len - len(line))
        sys.stdout.write("\r" + line + pad)
        sys.stdout.flush()
        self.last_render_time = now
        self.last_line_len = len(line)

    def update(self, payload: dict[str, Any]) -> None:
        if self.done:
            return
        stage = payload.get("stage", "update")
        stats = payload.get("stats", {})
        elapsed = time.perf_counter() - self.start_time

        scanned = int(stats.get("scanned", 0))
        processed = int(payload.get("processed", 0))
        parsed = int(stats.get("parsed", 0))
        duplicates = int(stats.get("duplicate_messages", 0))
        claims = int(stats.get("claims_upserted", 0))

        progress_current = scanned
        progress_total: int | None = None

        effective_limit = payload.get("effective_limit")
        if isinstance(effective_limit, int) and effective_limit > 0:
            progress_current = processed
            progress_total = effective_limit
        else:
            total_files = payload.get("total_files")
            start_index = int(payload.get("start_index", 0))
            if isinstance(total_files, int) and total_files > start_index:
                progress_total = total_files - start_index
                progress_current = scanned

        rate = (processed / elapsed) if elapsed > 0 else 0.0
        if progress_total and progress_total > 0:
            ratio = progress_current / progress_total
            remaining = max(0, progress_total - progress_current)
            eta = remaining / rate if rate > 0 else None
            bar = self._build_bar(ratio)
            line = (
                f"[{bar}] {ratio * 100:6.2f}% "
                f"{progress_current:,}/{progress_total:,} | "
                f"proc {processed:,} | parsed {parsed:,} | dup {duplicates:,} | "
                f"claims {claims:,} | {rate:5.2f}/s | eta {self._fmt_duration(eta)}"
            )
        else:
            spinner = "|/-\\"[scanned % 4]
            line = (
                f"{spinner} scanned {scanned:,} | proc {processed:,} | parsed {parsed:,} | "
                f"dup {duplicates:,} | claims {claims:,} | {rate:5.2f}/s | elapsed {self._fmt_duration(elapsed)}"
            )

        force = stage in {"start", "done"}
        self._write_line(line, force=force)

        if stage == "done":
            self.done = True
            sys.stdout.write("\n")
            sys.stdout.flush()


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
    parser.add_argument(
        "--no-progress",
        action="store_true",
        help="Disable live progress bar output.",
    )
    args = parser.parse_args()

    run_limit = 0 if args.no_limit else args.limit
    settings = load_settings()
    pipeline = IngestionPipeline(settings)
    renderer = ProgressRenderer()
    total_files: int | None = None
    try:
        if not args.no_progress:
            total_files = pipeline.parser.count_email_paths()
            print(f"Total files detected: {total_files:,}")

        result = pipeline.run(
            limit=run_limit,
            start_index=args.start_index,
            resume=not args.no_resume,
            progress_callback=None if args.no_progress else renderer.update,
            total_files=total_files,
        )
        print(json.dumps(result, indent=2))
    finally:
        pipeline.close()


if __name__ == "__main__":
    main()
