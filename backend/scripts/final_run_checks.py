from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

from backend.config import load_settings
from backend.pipeline.graph_store import Neo4jGraphStore
from backend.pipeline.parser import EnronEmailParser
from backend.pipeline.retrieval import ContextRetriever


DEFAULT_QUESTIONS = [
    "Who is communicating with whom?",
    "What action items are currently open?",
]


@dataclass
class CheckResult:
    name: str
    passed: bool
    details: str


def _query_count(graph: Neo4jGraphStore, query: str, params: dict | None = None) -> int:
    rows = graph._read(query, params or {})
    if not rows:
        return 0
    return int(rows[0]["count"])


def _print_result(result: CheckResult) -> None:
    status = "PASS" if result.passed else "FAIL"
    print(f"[{status}] {result.name}: {result.details}")


def _run_checks(args: argparse.Namespace) -> int:
    settings = load_settings()
    graph = Neo4jGraphStore(settings)
    retriever = ContextRetriever(settings=settings, graph=graph)
    results: list[CheckResult] = []

    try:
        ping_ok = graph.ping()
        results.append(CheckResult("neo4j_ping", ping_ok, f"connected={ping_ok}"))

        message_count = _query_count(graph, "MATCH (m:Message) RETURN count(m) AS count")
        person_count = _query_count(graph, "MATCH (p:Person) RETURN count(p) AS count")
        claim_count = _query_count(graph, "MATCH (c:Claim) RETURN count(c) AS count")
        evidence_count = _query_count(graph, "MATCH (e:Evidence) RETURN count(e) AS count")
        merge_count = _query_count(graph, "MATCH (op:MergeOperation) RETURN count(op) AS count")

        results.extend(
            [
                CheckResult(
                    "messages_present",
                    message_count >= args.min_messages,
                    f"count={message_count}, min={args.min_messages}",
                ),
                CheckResult(
                    "people_present",
                    person_count >= args.min_people,
                    f"count={person_count}, min={args.min_people}",
                ),
                CheckResult(
                    "claims_present",
                    claim_count >= args.min_claims,
                    f"count={claim_count}, min={args.min_claims}",
                ),
                CheckResult(
                    "evidence_present",
                    evidence_count >= args.min_evidence,
                    f"count={evidence_count}, min={args.min_evidence}",
                ),
                CheckResult(
                    "merge_ops_present",
                    merge_count >= args.min_merges,
                    f"count={merge_count}, min={args.min_merges}",
                ),
            ]
        )

        ungrounded_claims = _query_count(
            graph,
            """
            MATCH (c:Claim)
            WHERE NOT (c)-[:SUPPORTED_BY]->(:Evidence)
            RETURN count(c) AS count
            """,
        )
        invalid_evidence = _query_count(
            graph,
            """
            MATCH (e:Evidence)
            WHERE e.message_uid IS NULL OR trim(e.message_uid) = ''
               OR e.source_path IS NULL OR trim(e.source_path) = ''
               OR e.excerpt IS NULL OR trim(e.excerpt) = ''
            RETURN count(e) AS count
            """,
        )
        broken_merge_links = _query_count(
            graph,
            """
            MATCH (op:MergeOperation)
            WHERE NOT (op)-[:SOURCE]->() OR NOT (op)-[:TARGET]->()
            RETURN count(op) AS count
            """,
        )

        results.extend(
            [
                CheckResult("claims_are_grounded", ungrounded_claims == 0, f"ungrounded={ungrounded_claims}"),
                CheckResult("evidence_is_complete", invalid_evidence == 0, f"invalid={invalid_evidence}"),
                CheckResult("merge_links_intact", broken_merge_links == 0, f"broken={broken_merge_links}"),
            ]
        )

        if not args.skip_retrieval:
            questions = args.questions or DEFAULT_QUESTIONS
            for question in questions:
                pack = retriever.retrieve(question=question, top_k=args.top_k)
                hit_count = int(pack.get("count", 0))
                name = f"retrieval_hits[{question}]"
                results.append(
                    CheckResult(
                        name,
                        hit_count >= args.min_retrieval_items,
                        f"hits={hit_count}, min={args.min_retrieval_items}",
                    )
                )

        if args.expect_full_run:
            checkpoint_path = Path(settings.checkpoint_path)
            if not checkpoint_path.exists():
                results.append(
                    CheckResult(
                        "full_run_checkpoint_exists",
                        False,
                        f"missing checkpoint at {checkpoint_path}",
                    )
                )
            else:
                checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
                last_index = int(checkpoint.get("last_index", -1))
                parser = EnronEmailParser(settings.dataset_root)
                total_files = sum(1 for _ in parser.iter_email_paths())
                expected_last_index = total_files - 1
                results.append(
                    CheckResult(
                        "full_run_reached_dataset_end",
                        last_index >= expected_last_index,
                        (
                            f"last_index={last_index}, expected_last_index>={expected_last_index}, "
                            f"dataset_files={total_files}"
                        ),
                    )
                )
                completed_at = checkpoint.get("completed_at")
                results.append(
                    CheckResult(
                        "full_run_checkpoint_completed",
                        isinstance(completed_at, str) and bool(completed_at.strip()),
                        f"completed_at={completed_at!r}",
                    )
                )
    finally:
        graph.close()

    failed = 0
    for result in results:
        _print_result(result)
        if not result.passed:
            failed += 1

    print(f"\nSummary: total={len(results)} passed={len(results) - failed} failed={failed}")
    return 1 if failed else 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Validation checks for final Layer10 ingestion runs.")
    parser.add_argument("--min-messages", type=int, default=1)
    parser.add_argument("--min-people", type=int, default=1)
    parser.add_argument("--min-claims", type=int, default=1)
    parser.add_argument("--min-evidence", type=int, default=1)
    parser.add_argument("--min-merges", type=int, default=0)
    parser.add_argument("--skip-retrieval", action="store_true")
    parser.add_argument("--question", action="append", dest="questions")
    parser.add_argument("--top-k", type=int, default=8)
    parser.add_argument("--min-retrieval-items", type=int, default=1)
    parser.add_argument(
        "--expect-full-run",
        action="store_true",
        help="Assert checkpoint reached end of dataset (for --no-limit final ingestion run).",
    )
    args = parser.parse_args()
    raise SystemExit(_run_checks(args))


if __name__ == "__main__":
    main()
