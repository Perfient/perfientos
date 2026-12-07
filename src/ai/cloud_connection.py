"""
Encrypted local storage and opt-in auto-registration for Perfient Cloud Router.

Users do not need to manually configure PERFIENT_CLOUD_ROUTER_URL or
PERFIENT_CLOUD_ROUTER_API_KEY in `.env`. When a user clicks "Connect to Perfient Cloud"
in Settings, this store registers a unique per-box account on the central server,
encrypts the returned API key at rest with Fernet, and keeps outbound cloud calls
disabled until explicitly connected (or overridden via env variables).
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import requests

from ai.byok_keys import _resolve_fernet, mask_api_key
from ai.model_registry import model_registry
from core.database import connect_billing_db

DEFAULT_CLOUD_ROUTER_URL = "https://router.perfient.com"


def _validate_cloud_url(raw_url: str) -> str:
    cleaned = (raw_url or "").strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Cloud server URL must be a valid http:// or https:// URL.")
    return cleaned


class CloudConnectionStore:
    """Manages opt-in per-box registration credentials for the central Perfient Cloud Router."""

    def get_active_credentials(self) -> tuple[str, str, str] | None:
        """Return `(cloud_url, api_key, account_id)` if env override or saved registration exists."""
        env_url = os.environ.get("PERFIENT_CLOUD_ROUTER_URL", "").strip().rstrip("/")
        if env_url:
            env_key = os.environ.get("PERFIENT_CLOUD_ROUTER_API_KEY", "").strip()
            return env_url, env_key, ""

        model_registry.ensure_initialized()
        with connect_billing_db() as conn:
            row = conn.execute(
                "SELECT cloud_url, account_id, encrypted_api_key FROM cloud_connection WHERE id = 1"
            ).fetchone()
        if row is None:
            return None

        try:
            api_key = _resolve_fernet().decrypt(str(row["encrypted_api_key"]).encode("utf-8")).decode("utf-8")
        except Exception:
            return None
        return str(row["cloud_url"]).strip().rstrip("/"), api_key, str(row["account_id"]).strip()

    def get_status(self) -> dict[str, Any]:
        """Return non-secret connection status for UI display (never exposes raw API keys)."""
        env_url = os.environ.get("PERFIENT_CLOUD_ROUTER_URL", "").strip().rstrip("/")
        if env_url:
            env_key = os.environ.get("PERFIENT_CLOUD_ROUTER_API_KEY", "").strip()
            return {
                "connected": True,
                "mode": "env",
                "cloud_url": env_url,
                "default_cloud_url": DEFAULT_CLOUD_ROUTER_URL,
                "account_id": "",
                "key_hint": mask_api_key(env_key) if env_key else "",
                "connected_at": "",
            }

        model_registry.ensure_initialized()
        with connect_billing_db() as conn:
            row = conn.execute(
                "SELECT cloud_url, account_id, key_hint, connected_at FROM cloud_connection WHERE id = 1"
            ).fetchone()
        if row is not None:
            return {
                "connected": True,
                "mode": "registered",
                "cloud_url": str(row["cloud_url"]),
                "default_cloud_url": DEFAULT_CLOUD_ROUTER_URL,
                "account_id": str(row["account_id"]),
                "key_hint": str(row["key_hint"]),
                "connected_at": str(row["connected_at"]),
            }

        return {
            "connected": False,
            "mode": "disconnected",
            "cloud_url": "",
            "default_cloud_url": DEFAULT_CLOUD_ROUTER_URL,
            "account_id": "",
            "key_hint": "",
            "connected_at": "",
        }

    def connect(self, cloud_url: str | None = None, *, box_label: str = "") -> dict[str, Any]:
        """Register this Perfient Box with the central Perfient Cloud server and persist encrypted credentials."""
        model_registry.ensure_initialized()
        raw_target = (cloud_url or "").strip() or os.environ.get("PERFIENT_CLOUD_ROUTER_URL", "").strip() or DEFAULT_CLOUD_ROUTER_URL
        target_url = _validate_cloud_url(raw_target)

        with connect_billing_db() as conn:
            existing = conn.execute(
                "SELECT cloud_url FROM cloud_connection WHERE id = 1"
            ).fetchone()
        if existing is not None and str(existing["cloud_url"]).strip().rstrip("/") == target_url:
            return self.get_status()

        label = (box_label or "Perfient Box").strip()[:80] or "Perfient Box"
        resp = requests.post(
            f"{target_url}/api/cloud/register",
            json={"box_label": label},
            timeout=15.0,
        )
        resp.raise_for_status()
        payload = resp.json()
        account_id = str(payload.get("account_id") or "").strip()
        api_key = str(payload.get("api_key") or "").strip()
        if not account_id or not api_key:
            raise RuntimeError("Perfient Cloud server returned an incomplete registration response.")

        encrypted = _resolve_fernet().encrypt(api_key.encode("utf-8")).decode("utf-8")
        key_hint = mask_api_key(api_key)
        now_iso = datetime.now(timezone.utc).isoformat()

        with connect_billing_db() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO cloud_connection (
                    id, cloud_url, account_id, encrypted_api_key, key_hint, connected_at, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?, ?)
                """,
                (target_url, account_id, encrypted, key_hint, now_iso, now_iso),
            )
        return self.get_status()

    def disconnect(self) -> dict[str, Any]:
        """Remove saved local Perfient Cloud registration credentials."""
        model_registry.ensure_initialized()
        with connect_billing_db() as conn:
            conn.execute("DELETE FROM cloud_connection WHERE id = 1")
        return self.get_status()


cloud_connection_store = CloudConnectionStore()
