from __future__ import annotations

from typing import Any

from flask import Flask, jsonify, request
from flask_cors import CORS

from backend.config import load_settings
from backend.pipeline.graph_store import Neo4jGraphStore
from backend.pipeline.ingest import IngestionPipeline
from backend.pipeline.retrieval import ContextRetriever


settings = load_settings()
app = Flask(__name__)
CORS(app, origins=settings.cors_origins)


_graph_store: Neo4jGraphStore | None = None
_retriever: ContextRetriever | None = None


def _get_graph() -> Neo4jGraphStore:
    global _graph_store
    if _graph_store is None:
        _graph_store = Neo4jGraphStore(settings)
        _graph_store.ensure_schema()
    return _graph_store


def _get_retriever() -> ContextRetriever:
    global _retriever
    if _retriever is None:
        _retriever = ContextRetriever(settings=settings, graph=_get_graph())
    return _retriever


def _json_error(message: str, status_code: int = 400, details: Any | None = None):
    payload = {"ok": False, "error": message}
    if details is not None:
        payload["details"] = details
    return jsonify(payload), status_code


@app.get("/api/health")
def health():
    graph_ok = _get_graph().ping()
    return jsonify(
        {
            "ok": graph_ok,
            "service": "layer10-memory-api",
            "neo4j": "up" if graph_ok else "down",
            "schema_version": settings.schema_version,
            "extraction_version": settings.extraction_version,
        }
    )


@app.post("/api/ingest")
def ingest():
    body = request.get_json(silent=True) or {}
    limit = body.get("limit")
    start_index = int(body.get("start_index", 0))
    resume = bool(body.get("resume", True))

    pipeline = IngestionPipeline(settings)
    try:
        result = pipeline.run(limit=limit, start_index=start_index, resume=resume)
    finally:
        pipeline.close()
    return jsonify({"ok": True, "result": result})


@app.post("/api/query")
def query():
    body = request.get_json(silent=True) or {}
    question = (body.get("question") or "").strip()
    top_k = int(body.get("top_k", 10))
    if not question:
        return _json_error("question is required", 422)

    try:
        pack = _get_retriever().retrieve(question=question, top_k=top_k)
    except Exception as exc:
        return _json_error("query failed", 500, str(exc))
    return jsonify({"ok": True, "context_pack": pack})


@app.get("/api/graph/neighborhood")
def graph_neighborhood():
    node_type = (request.args.get("node_type") or "Person").strip()
    node_id = (request.args.get("node_id") or "").strip()
    hops = int(request.args.get("hops", "1"))
    limit = int(request.args.get("limit", "150"))
    if not node_id:
        return _json_error("node_id is required", 422)
    try:
        graph = _get_graph().get_neighborhood(node_type=node_type, node_id=node_id, hops=hops, limit=limit)
    except Exception as exc:
        return _json_error("graph neighborhood query failed", 500, str(exc))
    return jsonify({"ok": True, "graph": graph})


@app.get("/api/dedup/merges")
def dedup_merges():
    merge_scope = request.args.get("merge_scope")
    limit = int(request.args.get("limit", "100"))
    rows = _get_graph().list_recent_merges(merge_scope=merge_scope, limit=limit)
    return jsonify({"ok": True, "count": len(rows), "items": rows})


@app.post("/api/dedup/undo")
def undo_merge():
    body = request.get_json(silent=True) or {}
    merge_id = (body.get("merge_id") or "").strip()
    if not merge_id:
        return _json_error("merge_id is required", 422)
    undone = _get_graph().undo_merge(merge_id)
    if not undone:
        return _json_error(f"merge_id not found: {merge_id}", 404)
    return jsonify({"ok": True, "merge_id": merge_id, "active": False})


if __name__ == "__main__":
    app.run(host=settings.flask_host, port=settings.flask_port, debug=True)

