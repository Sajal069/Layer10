from __future__ import annotations

import argparse

from backend.config import load_settings
from backend.pipeline.graph_store import Neo4jGraphStore


def main() -> None:
    parser = argparse.ArgumentParser(description="Undo a recorded merge operation.")
    parser.add_argument("merge_id", type=str, help="Merge operation id, e.g. merge_abcd1234...")
    args = parser.parse_args()

    settings = load_settings()
    graph = Neo4jGraphStore(settings)
    try:
        ok = graph.undo_merge(args.merge_id)
    finally:
        graph.close()

    if not ok:
        raise SystemExit(f"Merge id not found: {args.merge_id}")
    print(f"Merge undone: {args.merge_id}")


if __name__ == "__main__":
    main()

