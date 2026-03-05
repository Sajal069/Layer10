from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from neo4j import GraphDatabase

from backend.config import Settings
from backend.models import ArtifactDedupDecision, ClaimCandidate, EmailArtifact, PersonRef


def _utc_now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


class Neo4jGraphStore:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.driver = GraphDatabase.driver(
            settings.neo4j_uri,
            auth=(settings.neo4j_user, settings.neo4j_password),
        )
        self.database = settings.neo4j_database

    def close(self) -> None:
        self.driver.close()

    def _write(self, query: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        with self.driver.session(database=self.database) as session:
            result = session.run(query, params or {})
            return [dict(row) for row in result]

    def _read(self, query: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        with self.driver.session(database=self.database) as session:
            result = session.run(query, params or {})
            return [dict(row) for row in result]

    def ping(self) -> bool:
        try:
            rows = self._read("RETURN 1 AS ok")
            return bool(rows and rows[0].get("ok") == 1)
        except Exception:
            return False

    def ensure_schema(self) -> None:
        statements = [
            "CREATE CONSTRAINT message_uid_unique IF NOT EXISTS FOR (m:Message) REQUIRE m.message_uid IS UNIQUE",
            "CREATE CONSTRAINT person_id_unique IF NOT EXISTS FOR (p:Person) REQUIRE p.person_id IS UNIQUE",
            "CREATE CONSTRAINT topic_key_unique IF NOT EXISTS FOR (t:Topic) REQUIRE t.topic_key IS UNIQUE",
            "CREATE CONSTRAINT claim_key_unique IF NOT EXISTS FOR (c:Claim) REQUIRE c.claim_key IS UNIQUE",
            "CREATE CONSTRAINT claim_id_unique IF NOT EXISTS FOR (c:Claim) REQUIRE c.claim_id IS UNIQUE",
            "CREATE CONSTRAINT evidence_id_unique IF NOT EXISTS FOR (e:Evidence) REQUIRE e.evidence_id IS UNIQUE",
            "CREATE CONSTRAINT merge_id_unique IF NOT EXISTS FOR (m:MergeOperation) REQUIRE m.merge_id IS UNIQUE",
            "CREATE CONSTRAINT alias_key_unique IF NOT EXISTS FOR (a:PersonAlias) REQUIRE a.alias_key IS UNIQUE",
            "CREATE FULLTEXT INDEX message_search IF NOT EXISTS FOR (m:Message) ON EACH [m.subject, m.body_excerpt]",
            "CREATE FULLTEXT INDEX claim_search IF NOT EXISTS FOR (c:Claim) ON EACH [c.claim_text, c.claim_type]",
            "CREATE FULLTEXT INDEX topic_search IF NOT EXISTS FOR (t:Topic) ON EACH [t.label]",
        ]
        for statement in statements:
            self._write(statement)

    def upsert_message(self, artifact: EmailArtifact, dedup: ArtifactDedupDecision) -> None:
        self._write(
            """
            MERGE (m:Message {message_uid: $message_uid})
            ON CREATE SET
              m.created_at = $now
            SET
              m.updated_at = $now,
              m.source_path = $source_path,
              m.mailbox = $mailbox,
              m.message_id = $message_id,
              m.subject = $subject,
              m.normalized_subject = $normalized_subject,
              m.sent_at = $sent_at,
              m.sender_email = $sender_email,
              m.body_sha256 = $body_sha256,
              m.raw_sha256 = $raw_sha256,
              m.body_excerpt = $body_excerpt,
              m.artifact_status = $artifact_status,
              m.canonical_message_uid = $canonical_message_uid,
              m.merge_id = $merge_id,
              m.extraction_version = $extraction_version,
              m.schema_version = $schema_version
            WITH m
            OPTIONAL MATCH (canonical:Message {message_uid: $canonical_message_uid})
            FOREACH (_ IN CASE WHEN $is_duplicate AND canonical IS NOT NULL THEN [1] ELSE [] END |
              MERGE (m)-[r:DUPLICATE_OF]->(canonical)
              SET r.merge_id = $merge_id,
                  r.merge_type = $merge_type,
                  r.reason = $merge_reason,
                  r.score = $merge_score,
                  r.updated_at = $now
            )
            FOREACH (_ IN CASE WHEN $is_duplicate AND canonical IS NOT NULL THEN [1] ELSE [] END |
              MERGE (op:MergeOperation {merge_id: $merge_id})
              ON CREATE SET op.created_at = $now
              SET op.updated_at = $now,
                  op.active = true,
                  op.merge_scope = 'artifact',
                  op.merge_type = $merge_type,
                  op.reason = $merge_reason,
                  op.score = $merge_score
              MERGE (op)-[:SOURCE]->(m)
              MERGE (op)-[:TARGET]->(canonical)
            )
            """,
            {
                "message_uid": artifact.message_uid,
                "source_path": artifact.source_path,
                "mailbox": artifact.mailbox,
                "message_id": artifact.message_id,
                "subject": artifact.subject,
                "normalized_subject": artifact.normalized_subject,
                "sent_at": artifact.sent_at.isoformat() if artifact.sent_at else None,
                "sender_email": artifact.sender_email,
                "body_sha256": artifact.body_sha256,
                "raw_sha256": artifact.raw_sha256,
                "body_excerpt": artifact.body_text[:600],
                "artifact_status": "duplicate" if dedup.is_duplicate else "canonical",
                "canonical_message_uid": dedup.canonical_message_uid,
                "merge_id": dedup.merge_id,
                "merge_type": dedup.merge_type,
                "merge_reason": dedup.reason,
                "merge_score": dedup.score,
                "is_duplicate": dedup.is_duplicate,
                "now": _utc_now_iso(),
                "extraction_version": self.settings.extraction_version,
                "schema_version": self.settings.schema_version,
            },
        )

    def upsert_person(self, person: PersonRef) -> None:
        self._write(
            """
            MERGE (p:Person {person_id: $person_id})
            ON CREATE SET p.created_at = $now
            SET p.updated_at = $now,
                p.canonical_email = coalesce($canonical_email, p.canonical_email),
                p.display_name = coalesce($display_name, p.display_name),
                p.source = $source
            WITH p
            UNWIND $aliases AS alias
            MERGE (a:PersonAlias {alias_key: toLower(alias)})
            ON CREATE SET a.created_at = $now
            SET a.updated_at = $now, a.alias = alias
            MERGE (a)-[:ALIASES]->(p)
            """,
            {
                "person_id": person.person_id,
                "canonical_email": person.canonical_email,
                "display_name": person.display_name,
                "source": person.source,
                "aliases": person.aliases,
                "now": _utc_now_iso(),
            },
        )

    def link_message_person(self, message_uid: str, person_id: str, role: str) -> None:
        if role not in {"SENT", "TO", "CC", "BCC"}:
            raise ValueError(f"Unsupported person role: {role}")
        rel = role
        self._write(
            f"""
            MATCH (m:Message {{message_uid: $message_uid}})
            MATCH (p:Person {{person_id: $person_id}})
            MERGE (p)-[r:{rel}]->(m)
            SET r.updated_at = $now
            """,
            {
                "message_uid": message_uid,
                "person_id": person_id,
                "now": _utc_now_iso(),
            },
        )

    def upsert_topic(self, topic_key: str, label: str) -> None:
        self._write(
            """
            MERGE (t:Topic {topic_key: $topic_key})
            ON CREATE SET t.created_at = $now
            SET t.updated_at = $now, t.label = $label
            """,
            {"topic_key": topic_key, "label": label, "now": _utc_now_iso()},
        )

    def _supersede_action_conflicts(self, claim: ClaimCandidate) -> None:
        if claim.claim_type != "ACTION_ITEM":
            return
        if not claim.topic_key or not claim.subject_person_id:
            return

        valid_from = claim.valid_from.isoformat() if claim.valid_from else _utc_now_iso()
        self._write(
            """
            MATCH (existing:Claim {claim_type: 'ACTION_ITEM', is_current: true})-[:TOPIC]->(t:Topic {topic_key: $topic_key})
            MATCH (existing)-[:SUBJECT_PERSON]->(owner:Person)
            WHERE owner.person_id <> $subject_person_id
            SET existing.is_current = false,
                existing.status = 'superseded',
                existing.valid_to = $valid_from,
                existing.updated_at = $now
            """,
            {
                "topic_key": claim.topic_key,
                "subject_person_id": claim.subject_person_id,
                "valid_from": valid_from,
                "now": _utc_now_iso(),
            },
        )

    def upsert_claim(self, claim: ClaimCandidate, message_uid: str) -> None:
        self._supersede_action_conflicts(claim)

        params = {
            "claim_id": claim.claim_id,
            "claim_key": claim.claim_key,
            "claim_type": claim.claim_type,
            "claim_text": claim.claim_text,
            "confidence": claim.confidence,
            "subject_person_id": claim.subject_person_id,
            "object_person_id": claim.object_person_id,
            "topic_key": claim.topic_key,
            "polarity": claim.polarity,
            "valid_from": claim.valid_from.isoformat() if claim.valid_from else None,
            "valid_to": claim.valid_to.isoformat() if claim.valid_to else None,
            "is_current": claim.is_current,
            "status": "current" if claim.is_current else "historical",
            "now": _utc_now_iso(),
            "message_uid": message_uid,
            "evidence_id": claim.evidence.evidence_id if claim.evidence else None,
            "excerpt": claim.evidence.excerpt if claim.evidence else None,
            "source_path": claim.evidence.source_path if claim.evidence else None,
            "char_start": claim.evidence.char_start if claim.evidence else None,
            "char_end": claim.evidence.char_end if claim.evidence else None,
            "captured_at": claim.evidence.captured_at if claim.evidence else _utc_now_iso(),
        }

        self._write(
            """
            MERGE (c:Claim {claim_key: $claim_key})
            ON CREATE SET
              c.claim_id = $claim_id,
              c.created_at = $now,
              c.support_count = 0
            SET
              c.updated_at = $now,
              c.claim_type = $claim_type,
              c.claim_text = $claim_text,
              c.polarity = $polarity,
              c.confidence = CASE
                WHEN c.confidence IS NULL THEN $confidence
                WHEN c.confidence < $confidence THEN $confidence
                ELSE c.confidence
              END,
              c.valid_from = coalesce($valid_from, c.valid_from),
              c.valid_to = CASE WHEN $valid_to IS NOT NULL THEN $valid_to ELSE c.valid_to END,
              c.is_current = CASE WHEN $is_current IS NULL THEN c.is_current ELSE $is_current END,
              c.status = CASE WHEN $is_current THEN 'current' ELSE 'historical' END,
              c.support_count = coalesce(c.support_count, 0) + 1
            WITH c
            OPTIONAL MATCH (sp:Person {person_id: $subject_person_id})
            OPTIONAL MATCH (op:Person {person_id: $object_person_id})
            OPTIONAL MATCH (t:Topic {topic_key: $topic_key})
            OPTIONAL MATCH (m:Message {message_uid: $message_uid})
            FOREACH (_ IN CASE WHEN sp IS NOT NULL THEN [1] ELSE [] END | MERGE (c)-[:SUBJECT_PERSON]->(sp))
            FOREACH (_ IN CASE WHEN op IS NOT NULL THEN [1] ELSE [] END | MERGE (c)-[:OBJECT_PERSON]->(op))
            FOREACH (_ IN CASE WHEN t IS NOT NULL THEN [1] ELSE [] END | MERGE (c)-[:TOPIC]->(t))
            FOREACH (_ IN CASE WHEN m IS NOT NULL THEN [1] ELSE [] END | MERGE (c)-[:FROM_MESSAGE]->(m))
            FOREACH (_ IN CASE WHEN m IS NOT NULL AND $evidence_id IS NOT NULL THEN [1] ELSE [] END |
              MERGE (e:Evidence {evidence_id: $evidence_id})
              ON CREATE SET e.created_at = $now
              SET e.updated_at = $now,
                  e.message_uid = $message_uid,
                  e.source_path = $source_path,
                  e.excerpt = $excerpt,
                  e.char_start = $char_start,
                  e.char_end = $char_end,
                  e.captured_at = $captured_at
              MERGE (c)-[:SUPPORTED_BY]->(e)
              MERGE (e)-[:FROM_MESSAGE]->(m)
            )
            """,
            params,
        )

    def search_context(self, query_text: str, top_k: int = 12) -> list[dict[str, Any]]:
        params = {"q": query_text, "k": top_k}
        try:
            return self._read(
                """
                CALL db.index.fulltext.queryNodes('claim_search', $q) YIELD node, score
                OPTIONAL MATCH (node)-[:SUPPORTED_BY]->(e:Evidence)-[:FROM_MESSAGE]->(m:Message)
                RETURN
                  node.claim_id AS claim_id,
                  node.claim_type AS claim_type,
                  node.claim_text AS claim_text,
                  node.confidence AS confidence,
                  score AS score,
                  e.excerpt AS evidence_excerpt,
                  e.source_path AS source_path,
                  e.message_uid AS message_uid,
                  m.sent_at AS sent_at
                ORDER BY score DESC, node.confidence DESC
                LIMIT $k
                """,
                params,
            )
        except Exception:
            # Fallback when fulltext indexes are unavailable.
            return self._read(
                """
                MATCH (c:Claim)-[:SUPPORTED_BY]->(e:Evidence)-[:FROM_MESSAGE]->(m:Message)
                WHERE toLower(c.claim_text) CONTAINS toLower($q)
                RETURN
                  c.claim_id AS claim_id,
                  c.claim_type AS claim_type,
                  c.claim_text AS claim_text,
                  c.confidence AS confidence,
                  1.0 AS score,
                  e.excerpt AS evidence_excerpt,
                  e.source_path AS source_path,
                  e.message_uid AS message_uid,
                  m.sent_at AS sent_at
                ORDER BY c.confidence DESC
                LIMIT $k
                """,
                params,
            )

    def list_recent_merges(self, merge_scope: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        return self._read(
            """
            MATCH (op:MergeOperation)
            WHERE $merge_scope IS NULL OR op.merge_scope = $merge_scope
            OPTIONAL MATCH (op)-[:SOURCE]->(s)
            OPTIONAL MATCH (op)-[:TARGET]->(t)
            RETURN
              op.merge_id AS merge_id,
              op.merge_scope AS merge_scope,
              op.merge_type AS merge_type,
              op.reason AS reason,
              op.score AS score,
              op.active AS active,
              op.created_at AS created_at,
              labels(s)[0] AS source_label,
              coalesce(s.message_uid, s.person_id, s.claim_id, s.topic_key) AS source_id,
              labels(t)[0] AS target_label,
              coalesce(t.message_uid, t.person_id, t.claim_id, t.topic_key) AS target_id
            ORDER BY op.created_at DESC
            LIMIT $limit
            """,
            {"merge_scope": merge_scope, "limit": limit},
        )

    def undo_merge(self, merge_id: str) -> bool:
        rows = self._write(
            """
            MATCH (op:MergeOperation {merge_id: $merge_id})
            SET op.active = false, op.undone_at = $now
            WITH op
            OPTIONAL MATCH ()-[d:DUPLICATE_OF {merge_id: $merge_id}]->()
            DELETE d
            RETURN op.merge_id AS merge_id
            """,
            {"merge_id": merge_id, "now": _utc_now_iso()},
        )
        return bool(rows)

    def get_neighborhood(self, node_type: str, node_id: str, hops: int = 1, limit: int = 150) -> dict[str, Any]:
        label_map = {
            "Person": ("Person", "person_id"),
            "Message": ("Message", "message_uid"),
            "Claim": ("Claim", "claim_id"),
            "Topic": ("Topic", "topic_key"),
        }
        if node_type not in label_map:
            raise ValueError(f"Unsupported node_type: {node_type}")
        label, key = label_map[node_type]
        query = f"""
        MATCH (start:{label} {{{key}: $node_id}})
        CALL {{
          WITH start
          MATCH p=(start)-[*1..{max(1, min(hops, 3))}]-(n)
          WITH p LIMIT $limit
          RETURN nodes(p) AS ns, relationships(p) AS rs
        }}
        UNWIND ns AS node
        WITH collect(DISTINCT node) AS uniq_nodes, collect(rs) AS rel_collections
        UNWIND rel_collections AS rels
        UNWIND rels AS rel
        WITH uniq_nodes, collect(DISTINCT rel) AS uniq_rels
        RETURN
          [n IN uniq_nodes | {{
            id: coalesce(n.person_id, n.message_uid, n.claim_id, n.topic_key, toString(id(n))),
            label: labels(n)[0],
            props: properties(n)
          }}] AS nodes,
          [r IN uniq_rels | {{
            id: toString(id(r)),
            type: type(r),
            source: coalesce(startNode(r).person_id, startNode(r).message_uid, startNode(r).claim_id, startNode(r).topic_key, toString(id(startNode(r)))),
            target: coalesce(endNode(r).person_id, endNode(r).message_uid, endNode(r).claim_id, endNode(r).topic_key, toString(id(endNode(r)))),
            props: properties(r)
          }}] AS edges
        """
        rows = self._read(query, {"node_id": node_id, "limit": limit})
        if not rows:
            return {"nodes": [], "edges": []}
        return {"nodes": rows[0]["nodes"], "edges": rows[0]["edges"]}
