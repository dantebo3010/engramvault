"""Symmetric encryption at rest for sensitive values in SQLite settings table (Issue #22)."""

import base64
import hashlib
import logging
import os
from pathlib import Path
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

logger = logging.getLogger("engramvault.security.crypto")

ENC_PREFIX = "enc:v1:"

SECRET_SETTING_KEYS = frozenset(
    {
        "jev_api_key",
        "security_api_token",
        "security_signing_secret",
    }
)
SECRET_SETTING_PREFIXES = ("api_key:",)


class SecretDecryptionError(Exception):
    """Raised when an encrypted secret cannot be decrypted with the active master key."""


def is_secret_setting_key(key: str) -> bool:
    """Returns True if `key` stores a sensitive secret that must be encrypted at rest."""
    if not key:
        return False
    return key in SECRET_SETTING_KEYS or key.startswith(SECRET_SETTING_PREFIXES)


def _normalize_to_fernet_key(raw_key: str | bytes) -> bytes:
    """
    Accepts either a valid urlsafe-base64 32-byte Fernet key directly,
    or derives a deterministic 32-byte Fernet key from an arbitrary passphrase
    via PBKDF2-HMAC-SHA256.
    """
    key_bytes = raw_key.encode("utf-8") if isinstance(raw_key, str) else raw_key
    key_bytes = key_bytes.strip()
    try:
        # Validate if already a valid Fernet key
        Fernet(key_bytes)
        return key_bytes
    except Exception:
        derived = hashlib.pbkdf2_hmac(
            "sha256",
            key_bytes,
            b"engramvault-settings-master-key-v1",
            100_000,
            dklen=32,
        )
        return base64.urlsafe_b64encode(derived)


class SecretCipher:
    """
    Fernet (AES-128-CBC + HMAC-SHA256) cipher for encrypting secret settings at rest.

    Master key resolution order:
    1. Explicit `master_key` argument
    2. `ENGRAMVAULT_MASTER_KEY` or `MEMORIA_MASTER_KEY` environment variable
    3. External keyfile (`ENGRAMVAULT_MASTER_KEY_FILE` or `<db_dir>/.engramvault.key`, mode 0600),
       auto-generated outside `vault.db` so SQLite backups do not contain the decryption key.
    """

    def __init__(self, db_path: Optional[Path | str] = None, master_key: Optional[str] = None):
        self.key_source = "ephemeral"
        self.key_file_path: Optional[Path] = None
        resolved_key = self._resolve_master_key(db_path=db_path, explicit_key=master_key)
        self._fernet = Fernet(resolved_key)

    def _resolve_master_key(
        self,
        db_path: Optional[Path | str],
        explicit_key: Optional[str],
    ) -> bytes:
        if explicit_key and explicit_key.strip():
            self.key_source = "explicit"
            return _normalize_to_fernet_key(explicit_key)

        env_key = (
            os.getenv("ENGRAMVAULT_MASTER_KEY")
            or os.getenv("MEMORIA_MASTER_KEY")
            or ""
        ).strip()
        if env_key:
            self.key_source = "env"
            return _normalize_to_fernet_key(env_key)

        # Resolve external keyfile outside vault.db
        env_keyfile = (
            os.getenv("ENGRAMVAULT_MASTER_KEY_FILE")
            or os.getenv("MEMORIA_MASTER_KEY_FILE")
            or ""
        ).strip()

        key_path: Optional[Path] = None
        if env_keyfile:
            key_path = Path(env_keyfile)
        elif db_path and str(db_path) != ":memory:":
            key_path = Path(db_path).parent / ".engramvault.key"

        if key_path is not None:
            self.key_file_path = key_path
            if key_path.exists():
                self.key_source = "keyfile"
                raw = key_path.read_text(encoding="utf-8").strip()
                if raw:
                    return _normalize_to_fernet_key(raw)

            key_path.parent.mkdir(parents=True, exist_ok=True)
            fresh_key = Fernet.generate_key()
            # Write with restrictive 0600 permissions so only the service user can read it
            fd = os.open(str(key_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(fresh_key)
            except Exception:
                try:
                    os.close(fd)
                except OSError:
                    pass
                raise
            try:
                os.chmod(key_path, 0o600)
            except OSError:
                pass
            self.key_source = "keyfile"
            logger.info("Generated external master keyfile for secret settings at %s", key_path)
            return fresh_key

        self.key_source = "ephemeral"
        return Fernet.generate_key()

    def is_encrypted(self, value: Optional[str]) -> bool:
        return bool(value and value.startswith(ENC_PREFIX))

    def encrypt(self, plaintext: str) -> str:
        """Encrypts plaintext into `enc:v1:<token>`. Empty or already-encrypted values pass through."""
        if not plaintext:
            return ""
        if self.is_encrypted(plaintext):
            return plaintext
        token = self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")
        return f"{ENC_PREFIX}{token}"

    def decrypt(self, stored: str) -> str:
        """
        Decrypts `enc:v1:<token>` back to plaintext.
        Legacy plaintext values (without `enc:v1:` prefix) are returned as-is for backward compatibility.
        Raises `SecretDecryptionError` if the token is corrupted or the master key does not match.
        """
        if not stored:
            return ""
        if not self.is_encrypted(stored):
            return stored
        token = stored[len(ENC_PREFIX) :].encode("ascii")
        try:
            return self._fernet.decrypt(token).decode("utf-8")
        except (InvalidToken, ValueError, UnicodeDecodeError) as exc:
            raise SecretDecryptionError(
                "Failed to decrypt secret setting: master key mismatch or corrupted ciphertext"
            ) from exc
