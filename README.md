# Layer10 Take-Home: Grounded Long-Term Memory (Enron + LangChain + Neo4j)

This repository implements a reproducible pipeline for:

1. Parsing and extracting structured memory from the Enron Email corpus.
2. Deduplicating artifacts/entities/claims with reversible merge records.
3. Storing a grounded memory graph in Neo4j.
4. Serving retrieval and graph APIs through Flask.
5. Exploring results in a lightweight Next.js visualization app.


## Corpus Used

- Corpus: Enron Email Dataset (`maildir` layout)
- Local files in this workspace:
  - `enron_mail_20150507.tar.gz`
  - `enron_mail_20150507/maildir/...`
- Upstream source used by most mirrors:
  - `https://www.cs.cmu.edu/~enron/enron_mail_20150507.tar.gz`

## Stack

- Extraction: LangChain (Ollama/OpenAI compatible) with deterministic fallback
- Graph store: Neo4j
- API: Flask + Flask-CORS
- UI: Next.js + `react-force-graph-2d`

## Core Ontology

- `Message`
  - Raw artifact metadata and canonical dedup pointer.
- `Person` + `PersonAlias`
  - Canonicalized entity identity from sender/recipient headers.
- `Topic`
  - Normalized topic labels extracted from subject/body.
- `Claim`
  - Memory assertions:
    - `COMMUNICATED_WITH`
    - `MENTIONS_TOPIC`
    - `ACTION_ITEM`
    - `DECISION`
- `Evidence`
  - Grounding link with excerpt + source path + offsets + message UID.
- `MergeOperation`
  - Auditable, reversible merge record (`artifact` scope currently implemented end-to-end).

## Deduplication Strategy

### 1) Artifact Dedup

- Exact dedup:
  - Message-ID match
  - Raw body hash match
  - Normalized body hash match
- Near dedup:
  - SimHash over quote-stripped body text
  - Hamming distance threshold + length-ratio guard
- Outcome:
  - Non-destructive link `(:Message)-[:DUPLICATE_OF]->(:Message)`
  - `MergeOperation` node with reason/score/type (`exact` or `near`)
  - JSONL merge ledger (`artifacts/merge_ledger.jsonl`)

### 2) Entity Canonicalization

- Primary key: normalized email (`person_id = stable hash(email)`).
- Fallback for missing emails: normalized display name key.
- Alias tracking: `PersonAlias` nodes linked to canonical `Person`.

### 3) Claim Dedup

- Claims use stable deterministic `claim_key` hashes by semantic signature.
- Neo4j `MERGE` on `claim_key` collapses repeats into one claim and increments `support_count`.
- Each repeat adds additional `Evidence` support.

### 4) Conflicts + Revisions

- `ACTION_ITEM` conflicts on same topic but different owner are automatically superseded:
  - prior claim `is_current=false`, `status='superseded'`, `valid_to=<new claim time>`
- Claims support `valid_from`, `valid_to`, `is_current`, `status`.

### 5) Reversibility

- All merge actions are tracked by `merge_id`.
- Undo API/script toggles merge inactive and removes `DUPLICATE_OF` links for that merge id.
- Underlying messages remain preserved (no destructive merge/deletes of source nodes).

## Grounding Contract

Every stored claim includes:

- `claim_type`, `claim_text`, `confidence`
- explicit support in `Evidence`:
  - `source_path`
  - `message_uid`
  - `excerpt`
  - `char_start`, `char_end` (when found)
  - `captured_at`

The retrieval API returns only evidence-backed items with citation strings.

## Versioning + Idempotency

- `schema_version` and `extraction_version` are stored on message/claim nodes.
- Ingestion is idempotent via Neo4j `MERGE`.
- Checkpoints are persisted:
  - `artifacts/checkpoints/ingest_state.json`
- Extraction outputs are cached per message:
  - `artifacts/extractions/<message_uid>.json`
- No model training is required in this implementation. Cached extraction outputs prevent repeated LLM calls.

## Project Layout

```text
backend/
  app.py                          Flask API
  config.py                       Environment settings
  models.py                       Core dataclasses
  pipeline/
    parser.py                     Enron email parsing (Windows-safe long paths)
    extractor.py                  LangChain structured extraction + fallback
    dedup.py                      Artifact/entity/topic canonicalization
    ingest.py                     End-to-end ingestion pipeline
    graph_store.py                Neo4j writes/queries/schema
    retrieval.py                  Context-pack retrieval logic
  scripts/
    ingest_emails.py
    export_context_examples.py
    final_run_checks.py
    undo_merge.py
frontend/
  app/page.tsx                    UI for query + graph + merge audit
  components/ForceGraphPanel.tsx  Graph visualization
docker-compose.yml                Neo4j local service
```

## Setup

### 1) Python dependencies

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

### 2) Environment

Set at least:

- `NEO4J_PASSWORD`
- `DATASET_ROOT` (defaults to `enron_mail_20150507/maildir`)

If using local Ollama:

- `LLM_BACKEND=ollama`
- `LLM_MODEL=llama3.1:8b`

If no model is available, extractor falls back to deterministic heuristics.

### 3) Start Neo4j

```bash
docker compose up -d neo4j
```

### 4) Run Flask API

```bash
python -m backend.app
```

API default: `http://localhost:8000`

### 5) Ingest sample data

```bash
python -m backend.scripts.ingest_emails --limit 2000
```

The script shows a live progress bar (percentage, ETA, rate, and counters).
Use `--no-progress` if you want plain output only.

For full corpus (no limit), use:

```bash
python -m backend.scripts.ingest_emails --no-limit
```

### 6) Export sample context packs

```bash
python -m backend.scripts.export_context_examples --top-k 8
```

### 7) Validate final run test cases

```bash
python -m backend.scripts.final_run_checks --expect-full-run
```

This script validates:

- Neo4j connectivity
- minimum graph counts (`Message`, `Person`, `Claim`, `Evidence`, `MergeOperation`)
- grounding integrity (`Claim -> Evidence`, evidence required fields)
- merge integrity (`MergeOperation` has `SOURCE` + `TARGET`)
- retrieval smoke checks
- checkpoint reached end of corpus when run with `--no-limit`

### 8) Run Next UI

```bash
cd frontend
npm install
set NEXT_PUBLIC_API_BASE=http://localhost:8000
npm run dev
```
Or 

```bash
cd frontend 
docker run -p 3000:3000 `  --mount type=bind,source="${PWD}",target=/app `  --mount type=volume,source=layer10_node_modules,target=/app/node_modules `  frontend
```

UI default: `http://localhost:3000`

## API Endpoints

- `GET /api/health`
- `POST /api/ingest`
  - body: `{ "limit": 500, "start_index": 0, "resume": true }`
  - use `limit: 0` for no-limit ingestion
- `POST /api/query`
  - body: `{ "question": "...", "top_k": 10 }`
- `GET /api/graph/neighborhood?node_type=Person&node_id=person_xxx&hops=2&limit=150`
- `GET /api/dedup/merges?merge_scope=artifact&limit=100`
- `POST /api/dedup/undo`
  - body: `{ "merge_id": "merge_xxx" }`

## Layer10 Adaptation Notes (Email + Slack + Jira/Linear)

- Unstructured + structured fusion:
  - Reuse `Claim` + `Evidence` contract across source adapters.
  - Add source-specific nodes (`SlackMessage`, `Ticket`, `Doc`) linked to shared `Topic`, `Project`, `Component` entities.
- Long-term memory policy:
  - Promote only claims above confidence/support thresholds.
  - Keep low-confidence items as ephemeral context outside durable graph.
- Grounding & safety:
  - Hard provenance requirement remains mandatory.
  - Support delete/redaction tombstones and claim invalidation events.
- Permissions:
  - Add source ACL labels/tags to `Evidence`.
  - Filter retrieval results by caller entitlements.
- Operations:
  - Incremental ingestion by source cursors.
  - Continuous quality metrics for extraction drift and merge anomalies.

## Multi-Step Delivery Plan

Current implementation provides the full baseline skeleton with runnable ingestion/API/UI.
Recommended next steps:

1. Run ingestion on a larger Enron slice and tune near-duplicate thresholds.
2. Add richer claim ontology (ownership changes, decision reversal links, ticket-style lifecycle states).
3. Add evaluation harness with precision/recall checks on sampled claims and merges.
