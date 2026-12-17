"""Lightweight, zero-dependency SQLite schema migration runner via PRAGMA user_version (Issue #23)."""

from dataclasses import dataclass
import logging
import sqlite3
from typing import Callable, List, Optional, Sequence

logger = logging.getLogger("engramvault.db.migrations")


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    apply: Callable[[sqlite3.Connection], None]


def _m001_initial_schema_backfill_and_indexes(conn: sqlite3.Connection) -> None:
    """
    Baseline migration (v1):
    - Ensures settings table exists for legacy DBs
    - Backfills statements_fts and decisions_fts when empty on populated DBs
    - Ensures partial embedding index and (provider, external_ref) index exist
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )

    s_cnt = conn.execute("SELECT COUNT(*) FROM statements").fetchone()[0]
    sf_cnt = conn.execute("SELECT COUNT(*) FROM statements_fts").fetchone()[0]
    if s_cnt > 0 and sf_cnt == 0:
        conn.execute(
            "INSERT INTO statements_fts(id, subject, predicate, object, notes) "
            "SELECT id, subject, predicate, object, COALESCE(notes, '') FROM statements"
        )

    d_cnt = conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
    df_cnt = conn.execute("SELECT COUNT(*) FROM decisions_fts").fetchone()[0]
    if d_cnt > 0 and df_cnt == 0:
        conn.execute(
            "INSERT INTO decisions_fts(id, topic, decision_text) "
            "SELECT id, topic, decision_text FROM decisions"
        )

    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_chunks_embedding_not_null ON chunks(id) WHERE embedding IS NOT NULL"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_conv_provider_extref ON conversations(provider, external_ref)"
    )


MIGRATIONS: List[Migration] = [
    Migration(
        version=1,
        name="initial_schema_backfill_and_indexes",
        apply=_m001_initial_schema_backfill_and_indexes,
    ),
]

LATEST_SCHEMA_VERSION: int = MIGRATIONS[-1].version if MIGRATIONS else 0


def get_user_version(conn: sqlite3.Connection) -> int:
    """Returns SQLite PRAGMA user_version."""
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def run_migrations(
    conn: sqlite3.Connection,
    migrations: Optional[Sequence[Migration]] = None,
) -> int:
    """
    Applies all pending migrations with version > PRAGMA user_version in ascending order.
    Each migration runs inside an atomic transaction; on failure, the transaction is rolled
    back and the exception is propagated without advancing user_version.
    """
    plan = sorted(migrations if migrations is not None else MIGRATIONS, key=lambda m: m.version)
    current_version = get_user_version(conn)

    for migration in plan:
        if migration.version <= current_version:
            continue

        logger.info("Applying SQLite migration v%d (%s)...", migration.version, migration.name)
        prev_isolation = conn.isolation_level
        try:
            # Ensure any implicit transaction is closed before starting an explicit one
            if conn.in_transaction:
                conn.commit()
            conn.isolation_level = None
            conn.execute("BEGIN")
            migration.apply(conn)
            conn.execute(f"PRAGMA user_version = {int(migration.version)}")
            conn.execute("COMMIT")
            current_version = migration.version
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            logger.error("SQLite migration v%d (%s) failed and was rolled back", migration.version, migration.name)
            raise
        finally:
            conn.isolation_level = prev_isolation

    return current_version
