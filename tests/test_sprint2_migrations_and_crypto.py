"""Tests for Sprint 2 issues: #23 (versioned SQLite migrations) and #22 (secrets encryption at rest)."""

import os
import sqlite3
import stat
import pytest

from engramvault.db.engine import Database
from engramvault.db.migrations import LATEST_SCHEMA_VERSION, Migration, get_user_version, run_migrations
from engramvault.security.crypto import ENC_PREFIX, SecretCipher, SecretDecryptionError


# --- Issue #23: Versioned SQLite Schema Migrations ---


def test_fresh_database_sets_user_version_to_latest(tmp_path):
    db = Database(tmp_path / "fresh.db")
    assert db.get_schema_version() == LATEST_SCHEMA_VERSION
    assert db.get_schema_version() >= 1


def test_legacy_database_version_zero_migrates_and_backfills_fts(tmp_path):
    db_path = tmp_path / "legacy.db"
    # Create a DB with statements/decisions populated, empty FTS5 tables, and user_version=0
    db0 = Database(db_path)
    with db0.get_connection() as conn:
        conn.execute(
            "INSERT INTO statements (id, statement_type, subject, predicate, object, author, is_current) "
            "VALUES ('s1', 'FACT', 'Proxmox', 'runs_on', 'homelab', 'user', 1)"
        )
        conn.execute("DELETE FROM statements_fts")
        conn.execute("PRAGMA user_version = 0")
        conn.commit()
        assert get_user_version(conn) == 0
        assert conn.execute("SELECT COUNT(*) FROM statements_fts").fetchone()[0] == 0

    # Re-initializing Database should run migration v1 and backfill statements_fts
    db1 = Database(db_path)
    assert db1.get_schema_version() == LATEST_SCHEMA_VERSION
    with db1.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM statements_fts").fetchone()[0] == 1


def test_migrations_are_idempotent_and_rollback_atomically_on_failure(tmp_path):
    db_path = tmp_path / "atomic_mig.db"
    db = Database(db_path)
    executed = []

    def m2_ok(conn):
        executed.append("m2")
        conn.execute("CREATE TABLE mig_test (id TEXT PRIMARY KEY)")

    def m3_fail(conn):
        executed.append("m3")
        conn.execute("INSERT INTO mig_test (id) VALUES ('should_rollback')")
        raise RuntimeError("Simulated migration crash")

    plan = [
        Migration(version=2, name="create_mig_test", apply=m2_ok),
        Migration(version=3, name="failing_migration", apply=m3_fail),
    ]

    with db.get_connection() as conn:
        with pytest.raises(RuntimeError, match="Simulated migration crash"):
            run_migrations(conn, migrations=plan)

        # v2 succeeded and committed; v3 rolled back completely and did NOT advance user_version
        assert get_user_version(conn) == 2
        assert conn.execute("SELECT COUNT(*) FROM mig_test").fetchone()[0] == 0

        # Re-running with only v2 must not execute m2 again (idempotent)
        executed.clear()
        final_v = run_migrations(conn, migrations=[plan[0]])
        assert final_v == 2
        assert executed == []


# --- Issue #22: Secrets Encryption at Rest ---


def test_secret_settings_are_encrypted_at_rest_and_non_secrets_stay_plain(tmp_path, monkeypatch):
    monkeypatch.delenv("ENGRAMVAULT_MASTER_KEY", raising=False)
    monkeypatch.delenv("MEMORIA_MASTER_KEY", raising=False)
    monkeypatch.delenv("ENGRAMVAULT_MASTER_KEY_FILE", raising=False)

    db_path = tmp_path / "vault.db"
    db = Database(db_path)

    db.set_setting("api_key:openai", "sk-live-secret-123456")
    db.set_setting("jev_api_key", "or-secret-abcdef")
    db.set_setting("security_api_token", "mem_super_token_999")
    db.set_setting("ui_language", "it")

    # High-level getters return plaintext seamlessly
    assert db.get_setting("api_key:openai") == "sk-live-secret-123456"
    assert db.get_setting("jev_api_key") == "or-secret-abcdef"
    assert db.get_setting("security_api_token") == "mem_super_token_999"
    assert db.get_setting("ui_language") == "it"

    # Raw SQLite values for secrets MUST be encrypted (enc:v1:...) and not contain plaintext
    with db.get_connection() as conn:
        raw_openai = conn.execute("SELECT value FROM settings WHERE key = 'api_key:openai'").fetchone()[0]
        raw_jev = conn.execute("SELECT value FROM settings WHERE key = 'jev_api_key'").fetchone()[0]
        raw_tok = conn.execute("SELECT value FROM settings WHERE key = 'security_api_token'").fetchone()[0]
        raw_lang = conn.execute("SELECT value FROM settings WHERE key = 'ui_language'").fetchone()[0]

    assert raw_openai.startswith(ENC_PREFIX) and "sk-live-secret" not in raw_openai
    assert raw_jev.startswith(ENC_PREFIX) and "or-secret" not in raw_jev
    assert raw_tok.startswith(ENC_PREFIX) and "mem_super_token" not in raw_tok
    assert raw_lang == "it"

    # Auto-generated external keyfile exists outside vault.db with 0600 permissions
    keyfile = tmp_path / ".engramvault.key"
    assert keyfile.exists()
    mode = stat.S_IMODE(os.stat(keyfile).st_mode)
    assert mode == 0o600


def test_transparent_migration_from_legacy_plaintext_secrets(tmp_path):
    db_path = tmp_path / "legacy_secrets.db"
    db = Database(db_path, master_key="test-passphrase-123")

    # Simulate pre-v2.17.0 plaintext secret rows directly in SQLite
    with db.get_connection() as conn:
        conn.execute(
            "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
            ("api_key:anthropic", "sk-ant-legacy-plain", "2026-01-01T00:00:00Z"),
        )
        conn.commit()

    # Re-opening DB transparently migrates legacy plaintext secrets to enc:v1:
    db2 = Database(db_path, master_key="test-passphrase-123")
    assert db2.get_setting("api_key:anthropic") == "sk-ant-legacy-plain"

    with db2.get_connection() as conn:
        raw = conn.execute("SELECT value FROM settings WHERE key = 'api_key:anthropic'").fetchone()[0]
    assert raw.startswith(ENC_PREFIX)
    assert "sk-ant-legacy-plain" not in raw


def test_wrong_master_key_raises_in_cipher_and_returns_default_in_db(tmp_path):
    db_path = tmp_path / "wrong_key.db"
    db_a = Database(db_path, master_key="correct-master-key")
    db_a.set_setting("api_key:gemini", "AIzaSy-secret-key")

    # Cipher directly raises SecretDecryptionError on wrong key
    with db_a.get_connection() as conn:
        raw = conn.execute("SELECT value FROM settings WHERE key = 'api_key:gemini'").fetchone()[0]
    wrong_cipher = SecretCipher(master_key="wrong-master-key")
    with pytest.raises(SecretDecryptionError):
        wrong_cipher.decrypt(raw)

    # Database.get_setting degrades safely to default instead of crashing server boot
    db_b = Database(db_path, master_key="wrong-master-key")
    assert db_b.get_setting("api_key:gemini", default="") == ""


def test_backup_with_strip_secrets_removes_secret_rows(tmp_path):
    db_path = tmp_path / "source.db"
    backup_path = tmp_path / "sanitized-backup.db"
    db = Database(db_path, master_key="backup-key")
    db.set_setting("api_key:openai", "sk-secret-backup-test")
    db.set_setting("ui_language", "en")

    db.backup_to(target_path=backup_path, keep=0, strip_secrets=True)

    bconn = sqlite3.connect(str(backup_path))
    try:
        keys = {row[0] for row in bconn.execute("SELECT key FROM settings").fetchall()}
    finally:
        bconn.close()

    assert "api_key:openai" not in keys
    assert "ui_language" in keys
