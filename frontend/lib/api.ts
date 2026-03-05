import type { ContextPack, MergeRecord, NeighborhoodGraph } from "./types";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

async function readJson<T>(res: Response): Promise<T> {
  const payload = await res.json();
  if (!res.ok || payload.ok === false) {
    throw new Error(payload.error ?? `HTTP ${res.status}`);
  }
  return payload as T;
}

export async function queryContextPack(question: string, topK = 8): Promise<ContextPack> {
  const res = await fetch(`${API_BASE}/api/query`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, top_k: topK }),
  });
  const payload = await readJson<{ ok: true; context_pack: ContextPack }>(res);
  return payload.context_pack;
}

export async function fetchNeighborhood(
  nodeType: string,
  nodeId: string,
  hops = 1,
  limit = 150
): Promise<NeighborhoodGraph> {
  const params = new URLSearchParams({
    node_type: nodeType,
    node_id: nodeId,
    hops: String(hops),
    limit: String(limit),
  });
  const res = await fetch(`${API_BASE}/api/graph/neighborhood?${params.toString()}`);
  const payload = await readJson<{ ok: true; graph: NeighborhoodGraph }>(res);
  return payload.graph;
}

export async function fetchMerges(limit = 100, mergeScope = "artifact"): Promise<MergeRecord[]> {
  const params = new URLSearchParams({ limit: String(limit), merge_scope: mergeScope });
  const res = await fetch(`${API_BASE}/api/dedup/merges?${params.toString()}`);
  const payload = await readJson<{ ok: true; items: MergeRecord[] }>(res);
  return payload.items;
}

export async function runIngest(limit = 500, resume = true): Promise<Record<string, unknown>> {
  const res = await fetch(`${API_BASE}/api/ingest`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ limit, resume }),
  });
  const payload = await readJson<{ ok: true; result: Record<string, unknown> }>(res);
  return payload.result;
}

