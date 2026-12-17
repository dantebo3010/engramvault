"""SQLite Database facade delegating domain persistence to focused repositories."""

from datetime import datetime, timedelta, timezone
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from engramvault.adapters.base import NormalizedConversation
from engramvault.db.migrations import get_user_version, run_migrations
from engramvault.db.models import DecisionRecord, RelationRecord, StatementRecord
from engramvault.db.repositories import (
    ContextRepository,
    ConversationRepository,
    GraphRepository,
    KnowledgeRepository,
    KnowledgeSearchRepository,
)
from engramvault.security.crypto import (
    SecretCipher,
    SecretDecryptionError,
    is_secret_setting_key,
)

logger = logging.getLogger("engramvault.db")

SCHEMA_PATH = Path(__file__).parent / "schema.sql"
_thread_local = threading.local()


def utc_now_iso() -> str:
    """Returns current UTC timestamp in ISO-8601 format (YYYY-MM-DDTHH:MM:SSZ)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Database:
    """Thread-safe SQLite facade for conversations, knowledge layer, graph, search, and settings."""

    def __init__(self, db_path: Path | str, master_key: Optional[str] = None):
        self.db_path = Path(db_path)
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._epoch_lock = threading.Lock()
        self._vector_epoch = 0
        self._cipher = SecretCipher(db_path=self.db_path, master_key=master_key)
        self._init_db()

        self._conversations = ConversationRepository(self.get_connection)
        self._knowledge = KnowledgeRepository(self.get_connection)
        self._graph = GraphRepository(self.get_connection)
        self._search = KnowledgeSearchRepository(self.get_connection)
        self._context = ContextRepository(self._knowledge, self._search)

    @property
    def vector_epoch(self) -> int:
        return self._vector_epoch

    def bump_vector_epoch(self) -> int:
        with self._epoch_lock:
            self._vector_epoch += 1
            return self._vector_epoch

    def get_connection(self) -> sqlite3.Connection:
        conns: Dict[str, sqlite3.Connection] = getattr(_thread_local, "conns", None)
        if conns is None:
            conns = {}
            _thread_local.conns = conns

        key = str(self.db_path.resolve())
        conn = conns.get(key)
        if conn is not None:
            try:
                conn.execute("SELECT 1")
                return conn
            except sqlite3.Error:
                conns.pop(key, None)

        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        conns[key] = conn
        return conn

    def _init_db(self):
        with self.get_connection() as conn:
            schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
            conn.executescript(schema_sql)
            run_migrations(conn)
        self.migrate_plaintext_secrets()

    def get_schema_version(self) -> int:
        with self.get_connection() as conn:
            return get_user_version(conn)

    def migrate_plaintext_secrets(self) -> int:
        """Transparently encrypts any legacy plaintext secret rows in `settings`."""
        migrated = 0
        now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with self.get_connection() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            updates = []
            for row in rows:
                k = row["key"]
                v = row["value"]
                if is_secret_setting_key(k) and v and not self._cipher.is_encrypted(v):
                    updates.append((self._cipher.encrypt(v), now_iso, k))
            if updates:
                conn.executemany(
                    "UPDATE settings SET value = ?, updated_at = ? WHERE key = ?",
                    updates,
                )
                conn.commit()
                migrated = len(updates)
                logger.info("Encrypted %d legacy plaintext secret setting(s) at rest", migrated)
        return migrated

    # --- Conversations ---

    def conversation_exists_by_hash(self, content_hash: str) -> bool:
        return self._conversations.exists_by_hash(content_hash)

    def get_conversation_by_external_ref(
        self, provider: str, external_ref: str
    ) -> Optional[Dict[str, Any]]:
        return self._conversations.get_by_external_ref(provider, external_ref)

    def insert_conversation_with_chunks(
        self,
        conv: NormalizedConversation,
        chunk_texts_with_vectors: List[Tuple[int, str, Optional[bytes]]],
    ) -> str:
        conv_id = self._conversations.insert_with_chunks(conv, chunk_texts_with_vectors)
        self.bump_vector_epoch()
        return conv_id

    def update_conversation_with_chunks(
        self,
        conv_id: str,
        conv: NormalizedConversation,
        chunk_texts_with_vectors: List[Tuple[int, str, Optional[bytes]]],
    ) -> Dict[str, Any]:
        res = self._conversations.update_with_chunks(conv_id, conv, chunk_texts_with_vectors)
        self.bump_vector_epoch()
        return res

    def deduplicate_conversations(self) -> Dict[str, int]:
        res = self._conversations.deduplicate_by_external_ref()
        if res.get("conversations_deleted", 0) > 0:
            self.bump_vector_epoch()
        return res

    def get_conversation(self, conv_id: str) -> Optional[Dict[str, Any]]:
        return self._conversations.get(conv_id)

    def list_conversations(
        self,
        limit: int = 50,
        offset: int = 0,
        provider: Optional[str] = None,
        query: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        return self._conversations.list(limit=limit, offset=offset, provider=provider, query=query)

    def delete_conversation(self, conv_id: str) -> bool:
        deleted = self._conversations.delete(conv_id)
        if deleted:
            self.bump_vector_epoch()
        return deleted

    def get_unenriched_conversations(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        return self._conversations.get_unenriched(limit=limit)

    def count_unenriched_conversations(self) -> int:
        return self._conversations.count_unenriched()

    def mark_conversation_enriched(self, conv_id: str, model_name: str, extracted_count: int):
        self._conversations.mark_enriched(conv_id, model_name, extracted_count)

    # --- Knowledge Layer ---

    def upsert_entity(self, name: str, category: str = "general") -> str:
        return self._knowledge.upsert_entity(name, category)

    def insert_statement(self, stmt: StatementRecord) -> str:
        return self._knowledge.insert_statement(stmt)

    def invalidate_statement(self, stmt_id: str, valid_until: str, supersedes_id: Optional[str] = None):
        self._knowledge.invalidate_statement(stmt_id, valid_until, supersedes_id)

    def insert_decision(self, dec: DecisionRecord) -> str:
        return self._knowledge.insert_decision(dec)

    def get_entities(self, category: Optional[str] = None) -> List[Dict[str, Any]]:
        return self._knowledge.get_entities(category=category)

    def get_entity_categories(self) -> List[str]:
        return self._knowledge.get_entity_categories()

    def get_statements(
        self,
        entity_id: Optional[str] = None,
        statement_type: Optional[str] = None,
        is_current: Optional[int] = None,
        predicate: Optional[str] = None,
        category: Optional[str] = None,
        categories: Optional[Any] = None,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        return self._knowledge.get_statements(
            entity_id=entity_id,
            statement_type=statement_type,
            is_current=is_current,
            predicate=predicate,
            category=category,
            categories=categories,
            limit=limit,
            offset=offset,
        )

    def get_entities_with_statements(self, category: Optional[str] = None) -> List[Dict[str, Any]]:
        return self._knowledge.get_entities_with_statements(category=category)

    def get_decisions(
        self,
        status: Optional[str] = None,
        query: Optional[str] = None,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        return self._knowledge.get_decisions(status=status, query=query, limit=limit, offset=offset)

    def get_timeline(
        self,
        subject: Optional[str] = None,
        query: Optional[str] = None,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        return self._knowledge.get_timeline(subject=subject, query=query, limit=limit, offset=offset)

    def update_statement(
        self,
        stmt_id: str,
        statement_type: Optional[str] = None,
        is_current: Optional[int] = None,
        notes: Optional[str] = None,
        conflict_json: Optional[str] = None,
    ) -> bool:
        return self._knowledge.update_statement(
            stmt_id=stmt_id,
            statement_type=statement_type,
            is_current=is_current,
            notes=notes,
            conflict_json=conflict_json,
        )

    def delete_statement(self, stmt_id: str) -> bool:
        return self._knowledge.delete_statement(stmt_id)

    def update_decision(
        self,
        dec_id: str,
        status: Optional[str] = None,
        decision_text: Optional[str] = None,
    ) -> bool:
        return self._knowledge.update_decision(dec_id=dec_id, status=status, decision_text=decision_text)

    def delete_decision(self, dec_id: str) -> bool:
        return self._knowledge.delete_decision(dec_id)

    def update_entity(
        self,
        entity_id: str,
        name: Optional[str] = None,
        category: Optional[str] = None,
    ) -> bool:
        return self._knowledge.update_entity(entity_id=entity_id, name=name, category=category)

    def delete_entity(self, entity_id: str) -> bool:
        return self._knowledge.delete_entity(entity_id)

    def reset_knowledge_layer(self):
        self._knowledge.reset_knowledge_layer()

    def get_conversation_knowledge(self, conv_id: str) -> Dict[str, Any]:
        return self._knowledge.get_conversation_knowledge(conv_id)

    def cleanup_heuristic_noise(self) -> Dict[str, int]:
        return self._knowledge.cleanup_heuristic_noise()

    # --- Graph ---

    def insert_relation(self, rel: RelationRecord) -> str:
        return self._graph.insert_relation(rel)

    def delete_relation(self, rel_id: str) -> bool:
        return self._graph.delete_relation(rel_id)

    def get_relations(
        self,
        entity_id: Optional[str] = None,
        relation_type: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        return self._graph.get_relations(
            entity_id=entity_id,
            relation_type=relation_type,
            limit=limit,
            offset=offset,
        )

    def find_related_entities(self, entity_ids: List[str], limit: int = 50) -> List[Dict[str, Any]]:
        return self._graph.find_related_entities(entity_ids=entity_ids, limit=limit)

    def get_entity_graph(self, entity_name_or_id: str, depth: int = 1) -> Dict[str, Any]:
        return self._graph.get_entity_graph(entity_name_or_id=entity_name_or_id, depth=depth)

    def merge_entities(self, source_id: str, target_id: str) -> Dict[str, Any]:
        return self._graph.merge_entities(source_id=source_id, target_id=target_id)

    def find_duplicate_entities(self, category: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        return self._graph.find_duplicate_entities(category=category, limit=limit)

    def get_curation_review_queue(
        self,
        item_type: Optional[str] = None,
        stale_days: int = 30,
        confidence_threshold: float = 0.7,
        limit: int = 50,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """
        Aggregates actionable curation items for periodic review (Issue #26):
        - `conflict`: current statements with unresolved `conflict_json`
        - `stale_decision`: decisions still in `EVALUATING` older than `stale_days`
        - `low_confidence`: current statements with `confidence < confidence_threshold`
        """
        cutoff_iso = (datetime.now(timezone.utc) - timedelta(days=max(0, int(stale_days)))).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        items: List[Dict[str, Any]] = []

        with self.get_connection() as conn:
            conflicts_rows = conn.execute(
                """
                SELECT id, statement_type, subject, predicate, object, confidence, valid_from, conflict_json, source_conversation_id
                FROM statements
                WHERE is_current = 1 AND conflict_json IS NOT NULL AND TRIM(conflict_json) != ''
                ORDER BY valid_from DESC
                """
            ).fetchall()

            stale_rows = conn.execute(
                """
                SELECT id, topic, decision_text, status, decided_at, source_conversation_id
                FROM decisions
                WHERE status = 'EVALUATING' AND decided_at <= ?
                ORDER BY decided_at ASC
                """,
                (cutoff_iso,),
            ).fetchall()

            low_conf_rows = conn.execute(
                """
                SELECT id, statement_type, subject, predicate, object, confidence, valid_from, source_conversation_id
                FROM statements
                WHERE is_current = 1 AND confidence < ?
                ORDER BY confidence ASC, valid_from DESC
                """,
                (float(confidence_threshold),),
            ).fetchall()

        if item_type in (None, "", "all", "conflict"):
            for r in conflicts_rows:
                items.append(
                    {
                        "item_type": "conflict",
                        "id": r["id"],
                        "title": f"{r['subject']} · {r['predicate']}",
                        "detail": r["object"],
                        "created_at": r["valid_from"],
                        "metadata": {
                            "statement_type": r["statement_type"],
                            "confidence": r["confidence"],
                            "conflict_json": r["conflict_json"],
                            "source_conversation_id": r["source_conversation_id"],
                        },
                    }
                )

        if item_type in (None, "", "all", "stale_decision"):
            for r in stale_rows:
                items.append(
                    {
                        "item_type": "stale_decision",
                        "id": r["id"],
                        "title": r["topic"],
                        "detail": r["decision_text"],
                        "created_at": r["decided_at"],
                        "metadata": {
                            "status": r["status"],
                            "source_conversation_id": r["source_conversation_id"],
                        },
                    }
                )

        if item_type in (None, "", "all", "low_confidence"):
            for r in low_conf_rows:
                items.append(
                    {
                        "item_type": "low_confidence",
                        "id": r["id"],
                        "title": f"{r['subject']} · {r['predicate']}",
                        "detail": r["object"],
                        "created_at": r["valid_from"],
                        "metadata": {
                            "statement_type": r["statement_type"],
                            "confidence": r["confidence"],
                            "source_conversation_id": r["source_conversation_id"],
                        },
                    }
                )

        safe_offset = max(0, int(offset))
        safe_limit = max(1, min(200, int(limit)))
        page = items[safe_offset : safe_offset + safe_limit]

        return {
            "status": "success",
            "counts": {
                "conflicts": len(conflicts_rows),
                "stale_decisions": len(stale_rows),
                "low_confidence": len(low_conf_rows),
                "total": len(conflicts_rows) + len(stale_rows) + len(low_conf_rows),
            },
            "filtered_total": len(items),
            "limit": safe_limit,
            "offset": safe_offset,
            "stale_days": stale_days,
            "confidence_threshold": confidence_threshold,
            "items": page,
        }

    # --- Backup & Maintenance (Issue #16) ---

    def backup_to(
        self,
        target_path: Optional[Path | str] = None,
        backup_dir: Optional[Path | str] = None,
        keep: int = 7,
        strip_secrets: bool = False,
    ) -> Dict[str, Any]:
        """Creates an atomic, defragmented online SQLite backup using `VACUUM INTO` and rotates old snapshots."""
        t0 = time.perf_counter()
        b_dir = Path(backup_dir) if backup_dir else (self.db_path.parent / "backups")
        b_dir.mkdir(parents=True, exist_ok=True)

        if target_path:
            t_path = Path(target_path)
            if t_path.is_dir():
                ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
                t_path = t_path / f"vault-backup-{ts_tag}.db"
            else:
                t_path.parent.mkdir(parents=True, exist_ok=True)
                b_dir = t_path.parent
        else:
            ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            t_path = b_dir / f"vault-backup-{ts_tag}.db"

        t_path_resolved = t_path.resolve()
        if t_path_resolved == self.db_path.resolve():
            raise ValueError("Il percorso di backup non può coincidere con il database attivo")
        if t_path_resolved.exists():
            t_path_resolved.unlink()

        with self.get_connection() as conn:
            conn.execute("VACUUM INTO ?", (str(t_path_resolved),))

        stripped_secrets = 0
        if strip_secrets and t_path_resolved.exists():
            bconn = sqlite3.connect(str(t_path_resolved))
            try:
                rows = bconn.execute("SELECT key FROM settings").fetchall()
                secret_keys = [(r[0],) for r in rows if is_secret_setting_key(r[0])]
                if secret_keys:
                    bconn.executemany("DELETE FROM settings WHERE key = ?", secret_keys)
                    bconn.commit()
                    stripped_secrets = len(secret_keys)
            finally:
                bconn.close()

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        size_bytes = t_path_resolved.stat().st_size if t_path_resolved.exists() else 0

        rotated = 0
        if keep and keep > 0:
            backups = sorted(
                b_dir.glob("vault-backup-*.db"),
                key=lambda p: (p.stat().st_mtime, p.name),
                reverse=True,
            )
            for old_b in backups[int(keep) :]:
                try:
                    old_b.unlink()
                    rotated += 1
                except Exception:
                    pass

        return {
            "status": "success",
            "path": str(t_path_resolved),
            "filename": t_path_resolved.name,
            "size_bytes": size_bytes,
            "duration_ms": elapsed_ms,
            "rotated_deleted": rotated,
            "created_at": utc_now_iso(),
        }

    def list_backups(self, backup_dir: Optional[Path | str] = None) -> List[Dict[str, Any]]:
        b_dir = Path(backup_dir) if backup_dir else (self.db_path.parent / "backups")
        if not b_dir.exists():
            return []
        files = sorted(
            b_dir.glob("*.db"),
            key=lambda p: (p.stat().st_mtime, p.name),
            reverse=True,
        )
        out = []
        for f in files:
            st = f.stat()
            out.append(
                {
                    "filename": f.name,
                    "path": str(f.resolve()),
                    "size_bytes": st.st_size,
                    "created_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            )
        return out

    # --- Search & Context ---

    def search_knowledge(
        self,
        query: str,
        limit: int = 15,
        category: Optional[str] = None,
        provider: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._search.search(query=query, limit=limit, category=category, provider=provider)

    def build_agent_context(
        self,
        query: Optional[str] = None,
        categories: Optional[Any] = None,
        max_facts: int = 50,
        max_decisions: int = 20,
    ) -> Dict[str, Any]:
        return self._context.build_agent_context(
            query=query,
            categories=categories,
            max_facts=max_facts,
            max_decisions=max_decisions,
        )

    # --- Stats & Settings ---

    def get_stats(self) -> Dict[str, int]:
        with self.get_connection() as conn:
            stats = {}
            for table in ("conversations", "messages", "chunks", "entities", "statements", "decisions", "relations"):
                stats[table] = conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"]
            stats["facts"] = conn.execute("SELECT COUNT(*) AS c FROM statements WHERE statement_type = 'FACT'").fetchone()["c"]
            stats["claims"] = conn.execute("SELECT COUNT(*) AS c FROM statements WHERE statement_type = 'CLAIM'").fetchone()["c"]
            return stats

    def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self.get_connection() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            if not row:
                return default
            raw_val = row["value"]
            if is_secret_setting_key(key) and raw_val:
                try:
                    return self._cipher.decrypt(raw_val)
                except SecretDecryptionError:
                    logger.warning(
                        "Unable to decrypt secret setting '%s' (master key mismatch). Returning default.",
                        key,
                    )
                    return default
            return raw_val

    def set_setting(self, key: str, value: str):
        now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        stored_val = self._cipher.encrypt(value) if (is_secret_setting_key(key) and value) else value
        with self.get_connection() as conn:
            conn.execute(
                "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                (key, stored_val, now_iso),
            )
            conn.commit()

    def get_all_settings(self, decrypt_secrets: bool = True) -> Dict[str, str]:
        with self.get_connection() as conn:
            out: Dict[str, str] = {}
            for row in conn.execute("SELECT key, value FROM settings").fetchall():
                k = row["key"]
                v = row["value"]
                if decrypt_secrets and is_secret_setting_key(k) and v:
                    try:
                        v = self._cipher.decrypt(v)
                    except SecretDecryptionError:
                        logger.warning("Unable to decrypt secret setting '%s' in get_all_settings", k)
                        v = ""
                out[k] = v
            return out
