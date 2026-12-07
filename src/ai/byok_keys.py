"""
Encrypted per-user Bring Your Own Key (BYOK) provider storage for PerfientOS.

Allows users to connect their own API keys from OpenAI, Anthropic Claude,
Google Gemini, Mistral AI, or any Custom OpenAI-Compatible endpoint.
Keys are encrypted at rest with Fernet and never returned in plaintext over HTTP.
"""
from __future__ import annotations

import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from cryptography.fernet import Fernet

from ai.model_registry import model_registry
from core.database import connect_billing_db, get_billing_db_path

BYOK_PROVIDERS: dict[str, dict[str, Any]] = {
    "openai": {
        "id": "openai",
        "name": "OpenAI",
        "api_style": "openai",
        "default_base_url": "https://api.openai.com/v1/chat/completions",
        "default_model": "gpt-4o",
        "suggested_models": ["gpt-4o", "gpt-4o-mini", "o3-mini"],
        "requires_base_url": False,
        "placeholder": "sk-proj-...",
    },
    "anthropic": {
        "id": "anthropic",
        "name": "Anthropic Claude",
        "api_style": "anthropic",
        "default_base_url": "https://api.anthropic.com/v1/messages",
        "default_model": "claude-3-7-sonnet-latest",
        "suggested_models": ["claude-3-7-sonnet-latest", "claude-3-5-sonnet-latest", "claude-3-5-haiku-latest"],
        "requires_base_url": False,
        "placeholder": "sk-ant-...",
    },
    "gemini": {
        "id": "gemini",
        "name": "Google Gemini",
        "api_style": "openai",
        "default_base_url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "default_model": "gemini-2.5-flash",
        "suggested_models": ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"],
        "requires_base_url": False,
        "placeholder": "AIza...",
    },
    "mistral": {
        "id": "mistral",
        "name": "Mistral AI",
        "api_style": "openai",
        "default_base_url": "https://api.mistral.ai/v1/chat/completions",
        "default_model": "mistral-large-latest",
        "suggested_models": ["mistral-large-latest", "mistral-small-latest", "codestral-latest"],
        "requires_base_url": False,
        "placeholder": "...",
    },
    "custom": {
        "id": "custom",
        "name": "Custom OpenAI-Compatible",
        "api_style": "openai",
        "default_base_url": "",
        "default_model": "",
        "suggested_models": [],
        "requires_base_url": True,
        "placeholder": "sk-...",
    },
}

_KEY_LOCK = threading.Lock()


def _resolve_fernet() -> Fernet:
    env_key = os.environ.get("PERFIENT_BYOK_ENCRYPTION_KEY", "").strip()
    if env_key:
        return Fernet(env_key.encode("utf-8"))

    db_dir = Path(get_billing_db_path()).resolve().parent
    key_path = db_dir / "byok.key"
    with _KEY_LOCK:
        if key_path.is_file():
            raw = key_path.read_bytes().strip()
            return Fernet(raw)
        key_path.parent.mkdir(parents=True, exist_ok=True)
        generated = Fernet.generate_key()
        key_path.write_bytes(generated)
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass
        return Fernet(generated)


def mask_api_key(raw_key: str) -> str:
    """Produce a safe redacted hint (never exposing the full secret)."""
    cleaned = (raw_key or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "••••"
    return f"{cleaned[:3]}...{cleaned[-4:]}"


def validate_base_url(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Base URL must be a valid http:// or https:// URL.")
    return cleaned.rstrip("/")


class BYOKKeyStore:
    """Encrypted storage and lookup for user-owned AI provider API keys."""

    @staticmethod
    def _ensure_ready() -> None:
        model_registry.ensure_initialized()

    @staticmethod
    def parse_byok_model(model_id: str | None) -> tuple[str, str] | None:
        """Parse 'byok/<provider>/<upstream_model>' into (provider, upstream_model)."""
        cleaned = (model_id or "").strip()
        if not cleaned.startswith("byok/"):
            return None
        parts = cleaned.split("/", 2)
        if len(parts) < 2:
            return None
        provider = parts[1].strip().lower()
        if provider not in BYOK_PROVIDERS:
            return None
        upstream = parts[2].strip() if len(parts) == 3 else ""
        return provider, upstream

    def upsert_key(
        self,
        *,
        user_id: str,
        provider: str,
        api_key: str | None = None,
        default_model: str | None = None,
        base_url: str | None = None,
        enabled: bool = True,
    ) -> dict[str, Any]:
        self._ensure_ready()
        clean_user = (user_id or "").strip()
        clean_provider = (provider or "").strip().lower()
        if not clean_user:
            raise ValueError("Authenticated user is required.")
        if clean_provider not in BYOK_PROVIDERS:
            raise ValueError(f"Unsupported BYOK provider: {clean_provider}")

        meta = BYOK_PROVIDERS[clean_provider]
        clean_base_url = validate_base_url(base_url) if base_url is not None else None
        clean_model = default_model.strip() if default_model is not None else None
        clean_key = api_key.strip() if api_key is not None else None
        if clean_key == "••••••••":
            clean_key = None

        now_iso = datetime.now(timezone.utc).isoformat()
        with connect_billing_db() as conn:
            existing = conn.execute(
                "SELECT * FROM user_provider_keys WHERE user_id = ? AND provider = ?",
                (clean_user, clean_provider),
            ).fetchone()

            if existing is None and not clean_key:
                raise ValueError("An API key is required.")

            if clean_key:
                encrypted_key = _resolve_fernet().encrypt(clean_key.encode("utf-8")).decode("utf-8")
                hint = mask_api_key(clean_key)
            else:
                encrypted_key = str(existing["encrypted_api_key"])
                hint = str(existing["key_hint"])

            eff_base_url = (
                clean_base_url
                if clean_base_url is not None
                else (str(existing["base_url"]) if existing is not None else meta["default_base_url"])
            )
            if clean_provider == "custom" and not eff_base_url:
                raise ValueError("Custom OpenAI-Compatible provider requires a base_url.")

            eff_model = (
                clean_model
                if clean_model is not None
                else (str(existing["default_model"]) if existing is not None else meta["default_model"])
            )
            if not eff_model:
                eff_model = meta["default_model"] or "default"

            created_at = str(existing["created_at"]) if existing is not None else now_iso

            conn.execute(
                """
                INSERT INTO user_provider_keys (
                    user_id, provider, encrypted_api_key, key_hint,
                    base_url, default_model, enabled, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, provider) DO UPDATE SET
                    encrypted_api_key = excluded.encrypted_api_key,
                    key_hint = excluded.key_hint,
                    base_url = excluded.base_url,
                    default_model = excluded.default_model,
                    enabled = excluded.enabled,
                    updated_at = excluded.updated_at
                """,
                (
                    clean_user,
                    clean_provider,
                    encrypted_key,
                    hint,
                    eff_base_url,
                    eff_model,
                    1 if enabled else 0,
                    created_at,
                    now_iso,
                ),
            )

        return self.get_provider_status(clean_user, clean_provider)

    def delete_key(self, user_id: str, provider: str) -> bool:
        self._ensure_ready()
        clean_provider = (provider or "").strip().lower()
        with connect_billing_db() as conn:
            cur = conn.execute(
                "DELETE FROM user_provider_keys WHERE user_id = ? AND provider = ?",
                (user_id, clean_provider),
            )
            return cur.rowcount > 0

    def get_provider_status(self, user_id: str, provider: str) -> dict[str, Any]:
        self._ensure_ready()
        meta = BYOK_PROVIDERS[provider]
        with connect_billing_db() as conn:
            row = conn.execute(
                "SELECT key_hint, base_url, default_model, enabled, updated_at FROM user_provider_keys WHERE user_id = ? AND provider = ?",
                (user_id, provider),
            ).fetchone()
        configured = row is not None
        return {
            "provider": provider,
            "name": meta["name"],
            "api_style": meta["api_style"],
            "configured": configured,
            "enabled": bool(row["enabled"]) if row else False,
            "key_hint": str(row["key_hint"]) if row else "",
            "base_url": str(row["base_url"]) if row else meta["default_base_url"],
            "default_model": str(row["default_model"]) if row else meta["default_model"],
            "suggested_models": list(meta["suggested_models"]),
            "requires_base_url": bool(meta["requires_base_url"]),
            "placeholder": meta["placeholder"],
            "updated_at": str(row["updated_at"]) if row else "",
        }

    def list_providers_for_user(self, user_id: str) -> list[dict[str, Any]]:
        self._ensure_ready()
        return [self.get_provider_status(user_id, pid) for pid in BYOK_PROVIDERS]

    def list_models_for_user(self, user_id: str) -> list[dict[str, Any]]:
        """Return selectable byok/<provider>/<model> entries for a user's configured keys."""
        providers = self.list_providers_for_user(user_id)
        models: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in providers:
            if not item["configured"] or not item["enabled"]:
                continue
            pid = item["provider"]
            candidates: list[str] = []
            if item["default_model"]:
                candidates.append(item["default_model"])
            for m in item["suggested_models"]:
                if m not in candidates:
                    candidates.append(m)
            for upstream_model in candidates:
                slug = f"byok/{pid}/{upstream_model}"
                if slug in seen:
                    continue
                seen.add(slug)
                models.append(
                    {
                        "id": slug,
                        "displayName": f"{upstream_model} ({item['name']} · Your Key)",
                        "name": f"{upstream_model} ({item['name']} · Your Key)",
                        "provider": pid,
                        "upstreamModelId": upstream_model,
                        "regionTag": "BYOK",
                        "billingMode": "byok",
                        "isFree": True,
                        "inputCreditRate": 0.0,
                        "outputCreditRate": 0.0,
                        "enabled": True,
                        "available": True,
                    }
                )
        return models

    def get_credentials_for_routing(self, user_id: str, provider: str) -> dict[str, Any] | None:
        """Server-internal helper to decrypt a user's BYOK key for outbound routing."""
        self._ensure_ready()
        clean_provider = (provider or "").strip().lower()
        if clean_provider not in BYOK_PROVIDERS:
            return None
        with connect_billing_db() as conn:
            row = conn.execute(
                """
                SELECT encrypted_api_key, base_url, default_model, enabled
                FROM user_provider_keys
                WHERE user_id = ? AND provider = ?
                """,
                (user_id, clean_provider),
            ).fetchone()
        if not row or not bool(row["enabled"]):
            return None
        decrypted_key = _resolve_fernet().decrypt(str(row["encrypted_api_key"]).encode("utf-8")).decode("utf-8")
        meta = BYOK_PROVIDERS[clean_provider]
        return {
            "provider": clean_provider,
            "name": meta["name"],
            "api_style": meta["api_style"],
            "api_key": decrypted_key,
            "base_url": str(row["base_url"]) or meta["default_base_url"],
            "default_model": str(row["default_model"]) or meta["default_model"],
        }


byok_key_store = BYOKKeyStore()
