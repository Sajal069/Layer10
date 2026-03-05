from __future__ import annotations

import argparse
import json
from pathlib import Path

from backend.config import load_settings
from backend.pipeline.graph_store import Neo4jGraphStore
from backend.pipeline.retrieval import ContextRetriever
from backend.utils.paths import ensure_parent_dir


DEFAULT_QUESTIONS = [
    "Who communicates most frequently with enron traders about gas?",
    "What action items are currently open around broadband topics?",
    "Show decisions that might have been reversed over time.",
]


def main() -> None:
    parser = argparse.ArgumentParser(description="Export sample grounded context packs.")
    parser.add_argument("--out", type=str, default="artifacts/context_packs/examples.json")
    parser.add_argument("--top-k", type=int, default=8)
    parser.add_argument("--question", action="append", dest="questions", help="Question to run (repeatable).")
    args = parser.parse_args()

    questions = args.questions or DEFAULT_QUESTIONS
    settings = load_settings()
    graph = Neo4jGraphStore(settings)
    retriever = ContextRetriever(settings, graph)
    packs = []
    try:
        for question in questions:
            packs.append(retriever.retrieve(question, top_k=args.top_k))
    finally:
        graph.close()

    out_path = Path(args.out)
    ensure_parent_dir(str(out_path))
    out_path.write_text(json.dumps({"questions": questions, "packs": packs}, indent=2), encoding="utf-8")
    print(f"Wrote {len(packs)} context packs to {out_path}")


if __name__ == "__main__":
    main()

