"use client";

import { FormEvent, useMemo, useState } from "react";

import { ForceGraphPanel } from "../components/ForceGraphPanel";
import { fetchMerges, fetchNeighborhood, queryContextPack, runIngest } from "../lib/api";
import type { ContextPack, MergeRecord, NeighborhoodGraph } from "../lib/types";

const EMPTY_GRAPH: NeighborhoodGraph = { nodes: [], edges: [] };

export default function HomePage() {
  const [question, setQuestion] = useState("Who is discussing broadband and telecom strategy?");
  const [contextPack, setContextPack] = useState<ContextPack | null>(null);
  const [queryLoading, setQueryLoading] = useState(false);
  const [queryError, setQueryError] = useState<string | null>(null);

  const [nodeType, setNodeType] = useState("Person");
  const [nodeId, setNodeId] = useState("");
  const [graph, setGraph] = useState<NeighborhoodGraph>(EMPTY_GRAPH);
  const [graphLoading, setGraphLoading] = useState(false);
  const [graphError, setGraphError] = useState<string | null>(null);

  const [merges, setMerges] = useState<MergeRecord[]>([]);
  const [mergeLoading, setMergeLoading] = useState(false);
  const [ingestLoading, setIngestLoading] = useState(false);

  const quickSummary = useMemo(() => {
    if (!contextPack) {
      return "No context pack yet.";
    }
    return `Retrieved ${contextPack.count} grounded snippets using ${contextPack.plan.keywords.length} keyword hints.`;
  }, [contextPack]);

  async function handleQuery(event: FormEvent) {
    event.preventDefault();
    setQueryLoading(true);
    setQueryError(null);
    try {
      const pack = await queryContextPack(question, 8);
      setContextPack(pack);
    } catch (error) {
      setQueryError(error instanceof Error ? error.message : "Query failed");
    } finally {
      setQueryLoading(false);
    }
  }

  async function handleGraphLoad(event: FormEvent) {
    event.preventDefault();
    if (!nodeId.trim()) {
      setGraphError("node_id is required.");
      return;
    }
    setGraphLoading(true);
    setGraphError(null);
    try {
      const nextGraph = await fetchNeighborhood(nodeType, nodeId.trim(), 2, 180);
      setGraph(nextGraph);
    } catch (error) {
      setGraphError(error instanceof Error ? error.message : "Graph fetch failed");
    } finally {
      setGraphLoading(false);
    }
  }

  async function loadMerges() {
    setMergeLoading(true);
    try {
      const items = await fetchMerges(30, "artifact");
      setMerges(items);
    } catch {
      setMerges([]);
    } finally {
      setMergeLoading(false);
    }
  }

  async function runSampleIngest() {
    setIngestLoading(true);
    try {
      await runIngest(200, true);
      await loadMerges();
    } finally {
      setIngestLoading(false);
    }
  }

  return (
    <main className="page-shell">
      <header className="hero">
        <div>
          <p className="eyebrow">Layer10 Take-Home</p>
          <h1>Grounded Memory Graph Console</h1>
          <p className="subtitle">
            Enron email ingestion with multi-level deduplication, Neo4j memory storage, and evidence-grounded retrieval.
          </p>
        </div>
        <div className="hero-actions">
          <button onClick={loadMerges} disabled={mergeLoading}>
            {mergeLoading ? "Refreshing merges..." : "Refresh merge audit"}
          </button>
          <button onClick={runSampleIngest} disabled={ingestLoading}>
            {ingestLoading ? "Ingesting..." : "Run sample ingest (200)"}
          </button>
        </div>
      </header>

      <section className="grid-two">
        <article className="panel">
          <h2>Query Retrieval API</h2>
          <form onSubmit={handleQuery} className="stack">
            <textarea value={question} onChange={(e) => setQuestion(e.target.value)} rows={4} />
            <button type="submit" disabled={queryLoading}>
              {queryLoading ? "Searching..." : "Get grounded context"}
            </button>
          </form>
          <p className="muted">{quickSummary}</p>
          {queryError ? <p className="error">{queryError}</p> : null}
          <div className="result-list">
            {(contextPack?.items ?? []).map((item) => (
              <div key={`${item.rank}-${item.message_uid}`} className="result-card">
                <p className="result-title">
                  #{item.rank} {item.claim_type ?? "Claim"} | score {item.score.toFixed(3)}
                </p>
                <p className="result-claim">{item.claim_text ?? "No claim text"}</p>
                <pre>{item.evidence_excerpt}</pre>
                <p className="citation">{item.citation}</p>
              </div>
            ))}
          </div>
        </article>

        <article className="panel">
          <h2>Graph Neighborhood</h2>
          <form onSubmit={handleGraphLoad} className="graph-form">
            <select value={nodeType} onChange={(e) => setNodeType(e.target.value)}>
              <option value="Person">Person</option>
              <option value="Message">Message</option>
              <option value="Claim">Claim</option>
              <option value="Topic">Topic</option>
            </select>
            <input
              type="text"
              placeholder="person_xxx / msg_xxx / claim_xxx / topic_xxx"
              value={nodeId}
              onChange={(e) => setNodeId(e.target.value)}
            />
            <button type="submit" disabled={graphLoading}>
              {graphLoading ? "Loading..." : "Load graph"}
            </button>
          </form>
          {graphError ? <p className="error">{graphError}</p> : null}
          <ForceGraphPanel graph={graph} />
        </article>
      </section>

      <section className="panel">
        <h2>Duplicate/Merge Audit</h2>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Merge ID</th>
                <th>Type</th>
                <th>Reason</th>
                <th>Score</th>
                <th>Source</th>
                <th>Target</th>
              </tr>
            </thead>
            <tbody>
              {merges.map((item) => (
                <tr key={item.merge_id}>
                  <td>{item.merge_id}</td>
                  <td>{item.merge_type}</td>
                  <td>{item.reason}</td>
                  <td>{Number(item.score ?? 0).toFixed(3)}</td>
                  <td>
                    {item.source_label}:{item.source_id}
                  </td>
                  <td>
                    {item.target_label}:{item.target_id}
                  </td>
                </tr>
              ))}
              {merges.length === 0 ? (
                <tr>
                  <td colSpan={6} className="muted">
                    No merge records loaded.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      </section>
    </main>
  );
}

