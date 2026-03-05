export type ApiEnvelope<T> = {
  ok: boolean;
  error?: string;
  details?: string;
} & T;

export type ContextPackItem = {
  rank: number;
  claim_id: string | null;
  claim_type: string | null;
  score: number;
  claim_text: string | null;
  evidence_excerpt: string;
  message_uid: string;
  source_path: string;
  sent_at: string | null;
  confidence: number | null;
  citation: string;
};

export type ContextPack = {
  question: string;
  generated_at: string;
  plan: {
    keywords: string[];
    entity_hints: string[];
    ambiguity: string | null;
  };
  count: number;
  items: ContextPackItem[];
};

export type GraphNode = {
  id: string;
  label: string;
  props: Record<string, unknown>;
};

export type GraphEdge = {
  id: string;
  type: string;
  source: string;
  target: string;
  props: Record<string, unknown>;
};

export type NeighborhoodGraph = {
  nodes: GraphNode[];
  edges: GraphEdge[];
};

export type MergeRecord = {
  merge_id: string;
  merge_scope: string;
  merge_type: string;
  reason: string;
  score: number;
  active: boolean;
  created_at: string;
  source_label: string;
  source_id: string;
  target_label: string;
  target_id: string;
};

