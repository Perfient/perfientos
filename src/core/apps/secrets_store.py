"""
Encrypted Per-App & Per-Agent Secrets Store for PerfientOS.
Stores user-configured environment secrets (e.g. .env.example keys or external agent
API keys) encrypted at rest via Fernet in the PerfientOS database.
"""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any

from core.database import connect_chat_db

logger = logging.getLogger(__name__)

_RESERVED_BRIDGE_TOKEN_KEY = "__PERFIENT_BRIDGE_TOKEN__"
_FALLBACK_KEY_BYTES: bytes | None = None


def _resolve_fernet_cipher():
    """Return an initialized Fernet cipher using PERFIENT_BYOK_ENCRYPTION_KEY or keyfile."""
    from cryptography.fernet import Fernet

    env_key = os.environ.get("PERFIENT_BYOK_ENCRYPTION_KEY", "").strip()
    if env_key:
        try:
            return Fernet(env_key.encode("utf-8"))
        except Exception:
            pass

    key_path_candidates: list[Path] = []
    explicit_path = os.environ.get("EXTENSION_SECRET_KEY_PATH", "").strip()
    if explicit_path:
        key_path_candidates.append(Path(explicit_path))
    else:
        key_path_candidates.append(Path("/app-data/extension-secrets.key"))
        try:
            with connect_chat_db() as conn:
                row = conn.execute("PRAGMA database_list").fetchone()
                if row and len(row) >= 3 and row[2]:
                    key_path_candidates.append(Path(row[2]).resolve().parent / "extension-secrets.key")
        except Exception:
            pass

    for key_path in key_path_candidates:
        try:
            if key_path.is_file():
                return Fernet(key_path.read_bytes().strip())
            key_path.parent.mkdir(parents=True, exist_ok=True)
            key_bytes = Fernet.generate_key()
            try:
                fd = os.open(str(key_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as handle:
                    handle.write(key_bytes)
            except FileExistsError:
                key_bytes = key_path.read_bytes().strip()
            return Fernet(key_bytes)
        except Exception:
            continue

    global _FALLBACK_KEY_BYTES
    if _FALLBACK_KEY_BYTES is None:
        _FALLBACK_KEY_BYTES = Fernet.generate_key()
    return Fernet(_FALLBACK_KEY_BYTES)


def _ensure_secrets_table() -> None:
    with connect_chat_db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS app_secrets (
                app_id TEXT NOT NULL,
                key TEXT NOT NULL,
                encrypted_value TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (app_id, key)
            )
            """
        )


def _mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 6:
        return "•" * len(value)
    return f"{value[:2]}{'•' * min(12, len(value) - 4)}{value[-2:]}"


def set_app_secrets(app_id: str, values: dict[str, str | None], *, allow_reserved: bool = False) -> list[str]:
    """Encrypt and upsert (or delete when blank/None) secrets for an app or agent scope."""
    _ensure_secrets_table()
    cipher = _resolve_fernet_cipher()
    now = time.time()
    updated_keys: list[str] = []

    with connect_chat_db() as conn:
        for raw_key, raw_val in (values or {}).items():
            key = str(raw_key or "").strip()
            if not key or (key.startswith("__") and not allow_reserved):
                continue
            if raw_val is None or str(raw_val).strip() == "":
                conn.execute("DELETE FROM app_secrets WHERE app_id = ? AND key = ?", (app_id, key))
            else:
                token = cipher.encrypt(str(raw_val).encode("utf-8")).decode("utf-8")
                conn.execute(
                    """
                    INSERT OR REPLACE INTO app_secrets (app_id, key, encrypted_value, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (app_id, key, token, now),
                )
            updated_keys.append(key)
    return updated_keys


def get_app_secrets_decrypted(app_id: str, *, include_reserved: bool = False) -> dict[str, str]:
    """Decrypt and return key/value secrets for trusted container/proxy runtime injection."""
    _ensure_secrets_table()
    cipher = _resolve_fernet_cipher()
    out: dict[str, str] = {}
    with connect_chat_db() as conn:
        rows = conn.execute(
            "SELECT key, encrypted_value FROM app_secrets WHERE app_id = ?",
            (app_id,),
        ).fetchall()
    for key, enc in rows:
        if not include_reserved and str(key).startswith("__"):
            continue
        try:
            out[str(key)] = cipher.decrypt(str(enc).encode("utf-8")).decode("utf-8")
        except Exception as exc:
            logger.warning("Could not decrypt secret '%s' for '%s': %s", key, app_id, exc)
    return out


def get_app_secrets_masked(app_id: str, detected_keys: list[str] | None = None) -> list[dict[str, Any]]:
    """Return UI-safe masked secret metadata (never exposes plaintext secret values)."""
    decrypted = get_app_secrets_decrypted(app_id, include_reserved=False)
    ordered_keys: list[str] = []
    detected_set = {str(k).strip() for k in (detected_keys or []) if str(k).strip()}

    for k in (detected_keys or []):
        ks = str(k).strip()
        if ks and ks not in ordered_keys:
            ordered_keys.append(ks)
    for k in sorted(decrypted.keys()):
        if k not in ordered_keys:
            ordered_keys.append(k)

    return [
        {
            "key": k,
            "configured": k in decrypted and bool(decrypted[k]),
            "masked": _mask_secret(decrypted[k]) if k in decrypted else "",
            "detected": k in detected_set,
        }
        for k in ordered_keys
    ]


def delete_app_secrets(app_id: str) -> None:
    """Remove all encrypted secrets for an uninstalled app."""
    _ensure_secrets_table()
    with connect_chat_db() as conn:
        conn.execute("DELETE FROM app_secrets WHERE app_id = ?", (app_id,))
