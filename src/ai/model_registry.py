"""
Perfient Model Registry: EU-compliant hosted frontier, open-weight, and self-hosted vLLM models.

Zero client trust: model pricing, free status, rate limits, and upstream provider
routing are resolved strictly from server-side DB configuration.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from core.config import (
    AZURE_OPENAI_EU_API_KEY,
    AZURE_OPENAI_EU_ENDPOINT,
    MISTRAL_EU_API_KEY,
    PERFIENT_ROUTER_DEFAULT_MODEL,
    PERFIENT_ROUTER_VLLM_URL,
    SCALEWAY_EU_API_KEY,
    VERTEX_EU_API_KEY,
    VERTEX_EU_PROJECT,
)

SUPPORTED_ROUTER_PROVIDERS = frozenset({
    "mistral-eu",
    "scaleway-eu",
    "azure-eu",
    "vertex-eu",
    "vllm-selfhosted",
})

DEFAULT_ROUTER_MODELS: list[dict[str, Any]] = [
    {
        "id": "perfient/mistral-small-eu-free",
        "display_name": "Mistral Small (EU Free)",
        "provider": "mistral-eu",
        "upstream_model_id": "mistral-small-latest",
        "region_tag": "EU-Hosted",
        "is_free": True,
        "input_credit_rate": 0.0,
        "output_credit_rate": 0.0,
        "rate_limit_rpm": 20,
        "enabled": True,
    },
    {
        "id": "perfient/mistral-large-eu",
        "display_name": "Mistral Large (EU)",
        "provider": "mistral-eu",
        "upstream_model_id": "mistral-large-latest",
        "region_tag": "EU-Hosted",
        "is_free": False,
        "input_credit_rate": 2.0,
        "output_credit_rate": 6.0,
        "rate_limit_rpm": 60,
        "enabled": True,
    },
    {
        "id": "perfient/llama-3.3-70b-eu",
        "display_name": "Llama 3.3 70B (Scaleway EU)",
        "provider": "scaleway-eu",
        "upstream_model_id": "llama-3.3-70b-instruct",
        "region_tag": "EU-Hosted",
        "is_free": False,
        "input_credit_rate": 1.0,
        "output_credit_rate": 1.5,
        "rate_limit_rpm": 60,
        "enabled": True,
    },
    {
        "id": "perfient/qwen-2.5-coder-32b-eu",
        "display_name": "Qwen 2.5 Coder 32B (Scaleway EU)",
        "provider": "scaleway-eu",
        "upstream_model_id": "qwen2.5-coder-32b-instruct",
        "region_tag": "EU-Hosted",
        "is_free": False,
        "input_credit_rate": 1.0,
        "output_credit_rate": 1.5,
        "rate_limit_rpm": 60,
        "enabled": True,
    },
    {
        "id": "perfient/gpt-4o-eu",
        "display_name": "GPT-4o (Azure EU)",
        "provider": "azure-eu",
        "upstream_model_id": "gpt-4o",
        "region_tag": "EU-Hosted",
        "is_free": False,
        "input_credit_rate": 3.0,
        "output_credit_rate": 10.0,
        "rate_limit_rpm": 60,
        "enabled": True,
    },
    {
        "id": "perfient/gemini-2.5-flash-eu",
        "display_name": "Gemini 2.5 Flash (Vertex EU)",
        "provider": "vertex-eu",
        "upstream_model_id": "google/gemini-2.5-flash",
        "region_tag": "EU-Hosted",
        "is_free": False,
        "input_credit_rate": 0.5,
        "output_credit_rate": 2.0,
        "rate_limit_rpm": 60,
        "enabled": True,
    },
    {
        "id": "perfient/vllm-selfhosted",
        "display_name": "Self-Hosted vLLM (EU)",
        "provider": "vllm-selfhosted",
        "upstream_model_id": "default",
        "region_tag": "EU-Self-Hosted",
        "is_free": True,
        "input_credit_rate": 0.0,
        "output_credit_rate": 0.0,
        "rate_limit_rpm": 60,
        "enabled": True,
    },
]


@dataclass(frozen=True)
class RouterModel:
    """Server-authoritative definition of a Perfient Router model."""

    id: str
    display_name: str
    provider: str
    upstream_model_id: str
    region_tag: str
    is_free: bool
    input_credit_rate: float
    output_credit_rate: float
    rate_limit_rpm: int
    enabled: bool = True

    def to_dict(self, *, available: bool | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": self.id,
            "displayName": self.display_name,
            "name": self.display_name,
            "provider": self.provider,
            "upstreamModelId": self.upstream_model_id,
            "regionTag": self.region_tag,
            "isFree": bool(self.is_free),
            "inputCreditRate": float(self.input_credit_rate),
            "outputCreditRate": float(self.output_credit_rate),
            "rateLimitRpm": int(self.rate_limit_rpm),
            "enabled": bool(self.enabled),
        }
        if available is not None:
            payload["available"] = bool(available)
        return payload


class ModelRegistry:
    """SQLite-backed registry for Perfient Router models."""

    def __init__(self) -> None:
        self._init_lock = threading.Lock()
        self._initialized_paths: set[str] = set()

    def ensure_initialized(self) -> None:
        from core.database import get_billing_db_path, init_billing_db

        db_path = get_billing_db_path()
        if db_path in self._initialized_paths and os.path.exists(db_path):
            return
        with self._init_lock:
            init_billing_db(db_path)
            self._initialized_paths.add(db_path)

    @staticmethod
    def is_provider_configured(provider: str) -> bool:
        """Check whether server-only credentials/endpoints exist for the EU provider."""
        p = (provider or "").strip().lower()
        if p == "mistral-eu":
            return bool(os.environ.get("MISTRAL_EU_API_KEY", MISTRAL_EU_API_KEY).strip())
        if p == "scaleway-eu":
            return bool(os.environ.get("SCALEWAY_EU_API_KEY", SCALEWAY_EU_API_KEY).strip())
        if p == "azure-eu":
            key = os.environ.get("AZURE_OPENAI_EU_API_KEY", AZURE_OPENAI_EU_API_KEY).strip()
            endpoint = os.environ.get("AZURE_OPENAI_EU_ENDPOINT", AZURE_OPENAI_EU_ENDPOINT).strip()
            return bool(key and endpoint)
        if p == "vertex-eu":
            key = os.environ.get("VERTEX_EU_API_KEY", VERTEX_EU_API_KEY).strip()
            project = os.environ.get("VERTEX_EU_PROJECT", VERTEX_EU_PROJECT).strip()
            return bool(key and project)
        if p == "vllm-selfhosted":
            return bool(os.environ.get("PERFIENT_ROUTER_VLLM_URL", PERFIENT_ROUTER_VLLM_URL).strip())
        return False

    def has_any_configured_provider(self) -> bool:
        from ai.cloud_connection import cloud_connection_store

        if cloud_connection_store.get_active_credentials() is not None:
            return True
        return any(self.is_provider_configured(p) for p in SUPPORTED_ROUTER_PROVIDERS)

    def _row_to_model(self, row: Any) -> RouterModel:
        return RouterModel(
            id=str(row["id"]),
            display_name=str(row["display_name"]),
            provider=str(row["provider"]),
            upstream_model_id=str(row["upstream_model_id"]),
            region_tag=str(row["region_tag"]),
            is_free=bool(row["is_free"]),
            input_credit_rate=float(row["input_credit_rate"]),
            output_credit_rate=float(row["output_credit_rate"]),
            rate_limit_rpm=int(row["rate_limit_rpm"]),
            enabled=bool(row["enabled"]),
        )

    def list_models(self, *, enabled_only: bool = True) -> list[RouterModel]:
        from core.database import connect_billing_db

        self.ensure_initialized()
        query = "SELECT * FROM router_models"
        if enabled_only:
            query += " WHERE enabled = 1"
        query += " ORDER BY is_free DESC, display_name ASC"
        with connect_billing_db() as conn:
            rows = conn.execute(query).fetchall()
        return [self._row_to_model(r) for r in rows]

    def get_model(self, model_id: str | None) -> RouterModel | None:
        from core.database import connect_billing_db

        cleaned = (model_id or "").strip()
        if not cleaned:
            cleaned = os.environ.get("PERFIENT_ROUTER_DEFAULT_MODEL", PERFIENT_ROUTER_DEFAULT_MODEL).strip()
        self.ensure_initialized()
        with connect_billing_db() as conn:
            row = conn.execute("SELECT * FROM router_models WHERE id = ?", (cleaned,)).fetchone()
        if not row:
            return None
        return self._row_to_model(row)

    def is_router_model(self, model_id: str | None) -> bool:
        cleaned = (model_id or "").strip()
        if not cleaned:
            return False
        if cleaned in {"frontier", "cloud"}:
            return True
        return self.get_model(cleaned) is not None

    def upsert_model(
        self,
        *,
        model_id: str,
        display_name: str,
        provider: str,
        upstream_model_id: str,
        region_tag: str = "EU-Hosted",
        is_free: bool = False,
        input_credit_rate: float = 0.0,
        output_credit_rate: float = 0.0,
        rate_limit_rpm: int = 60,
        enabled: bool = True,
    ) -> RouterModel:
        from core.database import connect_billing_db

        if provider not in SUPPORTED_ROUTER_PROVIDERS:
            raise ValueError(f"Unsupported Perfient Router provider: {provider}")
        self.ensure_initialized()
        now_iso = datetime.now(timezone.utc).isoformat()
        with connect_billing_db() as conn:
            conn.execute(
                """
                INSERT INTO router_models (
                    id, display_name, provider, upstream_model_id, region_tag,
                    is_free, input_credit_rate, output_credit_rate, rate_limit_rpm,
                    enabled, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    display_name = excluded.display_name,
                    provider = excluded.provider,
                    upstream_model_id = excluded.upstream_model_id,
                    region_tag = excluded.region_tag,
                    is_free = excluded.is_free,
                    input_credit_rate = excluded.input_credit_rate,
                    output_credit_rate = excluded.output_credit_rate,
                    rate_limit_rpm = excluded.rate_limit_rpm,
                    enabled = excluded.enabled,
                    updated_at = excluded.updated_at
                """,
                (
                    model_id,
                    display_name,
                    provider,
                    upstream_model_id,
                    region_tag,
                    1 if is_free else 0,
                    max(0.0, float(input_credit_rate)),
                    max(0.0, float(output_credit_rate)),
                    max(1, int(rate_limit_rpm)),
                    1 if enabled else 0,
                    now_iso,
                    now_iso,
                ),
            )
        model = self.get_model(model_id)
        if model is None:
            raise RuntimeError(f"Failed to persist model {model_id}")
        return model


model_registry = ModelRegistry()
