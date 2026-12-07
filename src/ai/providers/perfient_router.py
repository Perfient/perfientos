"""
Perfient Router: Unified EU-compliant AI router replacing OpenRouter.

Routes requests across EU-hosted providers (Mistral AI EU, Scaleway Generative APIs,
Azure OpenAI EU, Vertex AI EU), self-hosted vLLM endpoints, and per-user BYOK keys
(OpenAI, Anthropic Claude, Google Gemini, Mistral, Custom OpenAI-Compatible).

Compliance & Hardening:
- Zero client trust: pricing, is_free, and rate limits resolved solely server-side.
- GDPR: Zero prompt/completion payload logging; optional ZDR headers + local PII scrubbing.
- Atomic concurrency holds & settlements via CreditLedgerService.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Any, Iterator

import requests

from ai.byok_keys import byok_key_store
from ai.credit_ledger import (
    InsufficientCreditsError,
    RateLimitExceededError,
    credit_ledger,
)
from ai.model_registry import RouterModel, model_registry
from ai.providers.base import BaseModelProvider
from core.config import (
    AZURE_OPENAI_EU_API_KEY,
    AZURE_OPENAI_EU_API_VERSION,
    AZURE_OPENAI_EU_ENDPOINT,
    MISTRAL_EU_API_KEY,
    MISTRAL_EU_BASE_URL,
    PERFIENT_ROUTER_DEFAULT_MODEL,
    PERFIENT_ROUTER_ENFORCE_ZDR,
    PERFIENT_ROUTER_FREE_RPM,
    PERFIENT_ROUTER_VLLM_API_KEY,
    PERFIENT_ROUTER_VLLM_URL,
    SCALEWAY_EU_API_KEY,
    SCALEWAY_EU_BASE_URL,
    VERTEX_EU_API_KEY,
    VERTEX_EU_LOCATION,
    VERTEX_EU_PROJECT,
)

logger = logging.getLogger("perfient.router")

_PII_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b")
_PII_PHONE = re.compile(r"\b(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b")
_PII_CARD = re.compile(r"\b(?:\d{4}[-\s]?){3}\d{4}\b")
_PII_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_PII_IP = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")


def sanitize_pii(text: str) -> str:
    """Strip personal identifiers locally before outbound cloud calls."""
    if not text or not isinstance(text, str):
        return text or ""
    t = _PII_EMAIL.sub("[REDACTED_EMAIL]", text)
    t = _PII_PHONE.sub("[REDACTED_PHONE]", t)
    t = _PII_CARD.sub("[REDACTED_CARD]", t)
    t = _PII_SSN.sub("[REDACTED_SSN]", t)
    t = _PII_IP.sub("[REDACTED_IP]", t)
    return t


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def _estimate_messages_tokens(messages: list[dict[str, Any]]) -> int:
    total = 0
    for m in messages:
        total += _estimate_tokens(str(m.get("content") or "")) + 4
    return total


class UserRateLimiter:
    """Thread-safe sliding 60-second per-user rate limiter."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._windows: dict[tuple[str, str], deque[float]] = {}

    def check_and_consume(self, user_id: str, bucket_key: str, limit_rpm: int) -> None:
        effective_limit = max(1, int(limit_rpm))
        now = time.monotonic()
        cutoff = now - 60.0
        key = (user_id or "admin", bucket_key)
        with self._lock:
            dq = self._windows.setdefault(key, deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= effective_limit:
                retry_after = max(1, int(60.0 - (now - dq[0])) + 1)
                raise RateLimitExceededError(
                    f"Rate limit exceeded ({effective_limit} req/min). Please retry in {retry_after}s.",
                    retry_after=retry_after,
                )
            dq.append(now)

    def reset(self) -> None:
        with self._lock:
            self._windows.clear()


@dataclass
class ProviderCallSpec:
    url: str
    headers: dict[str, str]
    upstream_model: str
    api_style: str = "openai"  # "openai" | "anthropic"
    include_stream_options: bool = True


class EUProviderAdapter:
    """Base adapter for EU-hosted OpenAI-compatible and regional endpoints."""

    provider_id: str = ""

    def build_spec(self, upstream_model_id: str, *, enforce_zdr: bool) -> ProviderCallSpec:
        raise NotImplementedError

    @staticmethod
    def _base_headers(enforce_zdr: bool) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if enforce_zdr:
            headers["X-Zero-Data-Retention"] = "true"
        return headers


class MistralEUAdapter(EUProviderAdapter):
    provider_id = "mistral-eu"

    def build_spec(self, upstream_model_id: str, *, enforce_zdr: bool) -> ProviderCallSpec:
        api_key = os.environ.get("MISTRAL_EU_API_KEY", MISTRAL_EU_API_KEY).strip()
        if not api_key:
            raise ValueError("MISTRAL_EU_API_KEY is not configured on this server.")
        url = os.environ.get("MISTRAL_EU_BASE_URL", MISTRAL_EU_BASE_URL).strip()
        headers = self._base_headers(enforce_zdr)
        headers["Authorization"] = f"Bearer {api_key}"
        return ProviderCallSpec(
            url=url,
            headers=headers,
            upstream_model=upstream_model_id,
            include_stream_options=False,
        )


class ScalewayEUAdapter(EUProviderAdapter):
    provider_id = "scaleway-eu"

    def build_spec(self, upstream_model_id: str, *, enforce_zdr: bool) -> ProviderCallSpec:
        api_key = os.environ.get("SCALEWAY_EU_API_KEY", SCALEWAY_EU_API_KEY).strip()
        if not api_key:
            raise ValueError("SCALEWAY_EU_API_KEY is not configured on this server.")
        url = os.environ.get("SCALEWAY_EU_BASE_URL", SCALEWAY_EU_BASE_URL).strip()
        headers = self._base_headers(enforce_zdr)
        headers["Authorization"] = f"Bearer {api_key}"
        return ProviderCallSpec(
            url=url,
            headers=headers,
            upstream_model=upstream_model_id,
            include_stream_options=True,
        )


class AzureOpenAIEUAdapter(EUProviderAdapter):
    provider_id = "azure-eu"

    def build_spec(self, upstream_model_id: str, *, enforce_zdr: bool) -> ProviderCallSpec:
        api_key = os.environ.get("AZURE_OPENAI_EU_API_KEY", AZURE_OPENAI_EU_API_KEY).strip()
        endpoint = os.environ.get("AZURE_OPENAI_EU_ENDPOINT", AZURE_OPENAI_EU_ENDPOINT).strip().rstrip("/")
        api_version = os.environ.get("AZURE_OPENAI_EU_API_VERSION", AZURE_OPENAI_EU_API_VERSION).strip()
        if not api_key or not endpoint:
            raise ValueError("AZURE_OPENAI_EU_API_KEY and AZURE_OPENAI_EU_ENDPOINT must be configured.")
        url = f"{endpoint}/openai/deployments/{upstream_model_id}/chat/completions?api-version={api_version}"
        headers = self._base_headers(enforce_zdr)
        headers["api-key"] = api_key
        return ProviderCallSpec(
            url=url,
            headers=headers,
            upstream_model=upstream_model_id,
            include_stream_options=True,
        )


class VertexAIEUAdapter(EUProviderAdapter):
    provider_id = "vertex-eu"

    def build_spec(self, upstream_model_id: str, *, enforce_zdr: bool) -> ProviderCallSpec:
        api_key = os.environ.get("VERTEX_EU_API_KEY", VERTEX_EU_API_KEY).strip()
        project = os.environ.get("VERTEX_EU_PROJECT", VERTEX_EU_PROJECT).strip()
        location = os.environ.get("VERTEX_EU_LOCATION", VERTEX_EU_LOCATION).strip() or "europe-west4"
        if not api_key or not project:
            raise ValueError("VERTEX_EU_API_KEY and VERTEX_EU_PROJECT must be configured.")
        url = (
            f"https://{location}-aiplatform.googleapis.com/v1beta1/"
            f"projects/{project}/locations/{location}/endpoints/openapi/chat/completions"
        )
        headers = self._base_headers(enforce_zdr)
        headers["Authorization"] = f"Bearer {api_key}"
        return ProviderCallSpec(
            url=url,
            headers=headers,
            upstream_model=upstream_model_id,
            include_stream_options=True,
        )


class SelfHostedVLLMAdapter(EUProviderAdapter):
    provider_id = "vllm-selfhosted"

    def build_spec(self, upstream_model_id: str, *, enforce_zdr: bool) -> ProviderCallSpec:
        url = os.environ.get("PERFIENT_ROUTER_VLLM_URL", PERFIENT_ROUTER_VLLM_URL).strip()
        if not url:
            raise ValueError("PERFIENT_ROUTER_VLLM_URL is not configured on this server.")
        api_key = os.environ.get("PERFIENT_ROUTER_VLLM_API_KEY", PERFIENT_ROUTER_VLLM_API_KEY).strip()
        headers = self._base_headers(enforce_zdr)
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return ProviderCallSpec(
            url=url,
            headers=headers,
            upstream_model=upstream_model_id,
            include_stream_options=True,
        )


_EU_ADAPTERS: dict[str, EUProviderAdapter] = {
    "mistral-eu": MistralEUAdapter(),
    "scaleway-eu": ScalewayEUAdapter(),
    "azure-eu": AzureOpenAIEUAdapter(),
    "vertex-eu": VertexAIEUAdapter(),
    "vllm-selfhosted": SelfHostedVLLMAdapter(),
}


class PerfientRouterService:
    """Unified router dispatching across EU-hosted providers, vLLM, and user BYOK keys."""

    def __init__(self) -> None:
        self.rate_limiter = UserRateLimiter()

    @staticmethod
    def _build_messages(
        messages: list[dict[str, Any]],
        *,
        system_prompt: str | None = None,
        apply_pii_sanitization: bool = True,
    ) -> list[dict[str, Any]]:
        formatted: list[dict[str, Any]] = []
        if system_prompt:
            formatted.append({"role": "system", "content": system_prompt})
        for msg in messages:
            role = str(msg.get("role") or "user").strip()
            if role not in {"system", "user", "assistant", "tool"}:
                role = "user"
            content = msg.get("content", "")
            if isinstance(content, str) and apply_pii_sanitization and role == "user":
                content = sanitize_pii(content)
            entry = dict(msg)
            entry["role"] = role
            entry["content"] = content
            formatted.append(entry)
        return formatted

    def _resolve_target(
        self,
        model_id: str | None,
        *,
        user_id: str,
    ) -> tuple[str, RouterModel | None, ProviderCallSpec, str, str]:
        """
        Resolve model_id strictly server-side into:
        (resolved_model_id, router_model_or_none, call_spec, billing_mode, region_tag)
        """
        requested = (model_id or "").strip()
        if not requested or requested in {"frontier", "cloud"}:
            requested = os.environ.get("PERFIENT_ROUTER_DEFAULT_MODEL", PERFIENT_ROUTER_DEFAULT_MODEL).strip()

        byok_parsed = byok_key_store.parse_byok_model(requested)
        if byok_parsed is not None:
            provider, upstream_override = byok_parsed
            creds = byok_key_store.get_credentials_for_routing(user_id, provider)
            if not creds:
                raise ValueError(
                    f"No active personal API key configured for '{provider}'. Add your key in Settings -> Perfient Router & API Keys."
                )
            upstream_model = upstream_override or creds["default_model"]
            if creds["api_style"] == "anthropic":
                headers = {
                    "x-api-key": creds["api_key"],
                    "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json",
                }
                spec = ProviderCallSpec(
                    url=creds["base_url"],
                    headers=headers,
                    upstream_model=upstream_model,
                    api_style="anthropic",
                    include_stream_options=False,
                )
            else:
                headers = {
                    "Authorization": f"Bearer {creds['api_key']}",
                    "Content-Type": "application/json",
                }
                spec = ProviderCallSpec(
                    url=creds["base_url"],
                    headers=headers,
                    upstream_model=upstream_model,
                    api_style="openai",
                    include_stream_options=True,
                )
            return requested, None, spec, "byok", "BYOK"

        router_model = model_registry.get_model(requested)
        if router_model is None or not router_model.enabled:
            raise ValueError(f"Unknown or disabled Perfient Router model: {requested}")

        adapter = _EU_ADAPTERS.get(router_model.provider)
        if adapter is None:
            raise ValueError(f"No adapter registered for provider: {router_model.provider}")

        enforce_zdr = os.environ.get(
            "PERFIENT_ROUTER_ENFORCE_ZDR",
            "1" if PERFIENT_ROUTER_ENFORCE_ZDR else "0",
        ).strip() == "1"
        spec = adapter.build_spec(router_model.upstream_model_id, enforce_zdr=enforce_zdr)
        return router_model.id, router_model, spec, "router", router_model.region_tag

    @staticmethod
    def _build_upstream_payload(
        spec: ProviderCallSpec,
        messages: list[dict[str, Any]],
        *,
        temperature: float,
        max_tokens: int,
        stream: bool,
        tools: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if spec.api_style == "anthropic":
            sys_parts: list[str] = []
            anthropic_msgs: list[dict[str, Any]] = []
            for m in messages:
                if m["role"] == "system":
                    sys_parts.append(str(m.get("content") or ""))
                elif m["role"] in {"user", "assistant"}:
                    anthropic_msgs.append({"role": m["role"], "content": str(m.get("content") or "")})
            if not anthropic_msgs:
                anthropic_msgs = [{"role": "user", "content": ""}]
            payload: dict[str, Any] = {
                "model": spec.upstream_model,
                "messages": anthropic_msgs,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "stream": stream,
            }
            if sys_parts:
                payload["system"] = "\n\n".join(sys_parts)
            return payload

        payload = {
            "model": spec.upstream_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": stream,
        }
        if stream and spec.include_stream_options:
            payload["stream_options"] = {"include_usage": True}
        if tools:
            payload["tools"] = tools
        return payload

    @staticmethod
    def _extract_sync_content_and_usage(
        spec: ProviderCallSpec,
        data: dict[str, Any],
        formatted_messages: list[dict[str, Any]],
    ) -> tuple[str, int, int]:
        if spec.api_style == "anthropic":
            blocks = data.get("content") or []
            text_parts = [
                str(b.get("text") or "")
                for b in blocks
                if isinstance(b, dict) and b.get("type") == "text"
            ]
            content = "".join(text_parts)
            usage = data.get("usage") or {}
            prompt_tokens = int(usage.get("input_tokens") or 0)
            completion_tokens = int(usage.get("output_tokens") or 0)
        else:
            choices = data.get("choices") or []
            content = str((choices[0].get("message") or {}).get("content") or "") if choices else ""
            usage = data.get("usage") or {}
            prompt_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
            completion_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)

        if prompt_tokens == 0 and formatted_messages:
            prompt_tokens = _estimate_messages_tokens(formatted_messages)
        if completion_tokens == 0 and content:
            completion_tokens = _estimate_tokens(content)
        return content, prompt_tokens, completion_tokens

    def _preflight(
        self,
        *,
        user_id: str,
        request_id: str,
        resolved_id: str,
        router_model: RouterModel | None,
        billing_mode: str,
    ) -> bool:
        """Apply server-side rate limiting and atomic credit hold for paid models."""
        if router_model is not None:
            rpm = router_model.rate_limit_rpm
            if router_model.is_free:
                free_cap = int(os.environ.get("PERFIENT_ROUTER_FREE_RPM", PERFIENT_ROUTER_FREE_RPM) or 20)
                rpm = min(rpm, free_cap)
            self.rate_limiter.check_and_consume(user_id, resolved_id, rpm)

            if not router_model.is_free:
                credit_ledger.acquire_credit_hold(user_id, request_id, estimated_credits=1)
                return True
        else:
            # BYOK requests still respect generous abuse protection without touching credits
            self.rate_limiter.check_and_consume(user_id, f"byok:{billing_mode}", 120)
        return False

    def _finalize(
        self,
        *,
        user_id: str,
        request_id: str,
        resolved_id: str,
        provider_name: str,
        region_tag: str,
        billing_mode: str,
        router_model: RouterModel | None,
        hold_acquired: bool,
        prompt_tokens: int,
        completion_tokens: int,
        started_at: float,
        status: str,
    ) -> tuple[int, int]:
        latency_ms = max(0, int((time.monotonic() - started_at) * 1000))
        credits_used = 0
        balance_remaining = credit_ledger.get_balance(user_id)
        if router_model is not None and not router_model.is_free and status == "ok":
            raw_credits = credit_ledger.calculate_credits(
                prompt_tokens,
                completion_tokens,
                router_model.input_credit_rate,
                router_model.output_credit_rate,
                is_free=router_model.is_free,
            )
            credits_used, balance_remaining = credit_ledger.settle_credit_hold(
                user_id, request_id, raw_credits
            )
        elif hold_acquired:
            credit_ledger.release_credit_hold(request_id)

        credit_delta = -credits_used if credits_used > 0 else 0
        try:
            credit_ledger.record_usage_metadata(
                request_id=request_id,
                user_id=user_id,
                model_id=resolved_id,
                provider=provider_name,
                region_tag=region_tag,
                billing_mode=billing_mode,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                latency_ms=latency_ms,
                credit_delta=credit_delta,
                status=status,
            )
        except Exception:
            pass

        # GDPR: strictly log metadata only, never prompt/completion payloads
        logger.info(
            "perfient_router_request request_id=%s user_id=%s model_id=%s provider=%s region=%s billing_mode=%s prompt_tokens=%d completion_tokens=%d latency_ms=%d credit_delta=%d status=%s",
            request_id,
            user_id,
            resolved_id,
            provider_name,
            region_tag,
            billing_mode,
            prompt_tokens,
            completion_tokens,
            latency_ms,
            credit_delta,
            status,
        )
        return credits_used, balance_remaining

    @staticmethod
    def _remote_router_target() -> tuple[str, str] | None:
        from ai.cloud_connection import cloud_connection_store

        creds = cloud_connection_store.get_active_credentials()
        if not creds:
            return None
        return creds[0], creds[1]

    def _forward_remote_complete(
        self,
        remote_url: str,
        remote_key: str,
        model_id: str,
        formatted_messages: list[dict[str, Any]],
        *,
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None,
        user_id: str,
        apply_pii_sanitization: bool,
    ) -> dict[str, Any]:
        headers = {"Content-Type": "application/json", "X-Perfient-User": user_id}
        if remote_key:
            headers["Authorization"] = f"Bearer {remote_key}"
        payload: dict[str, Any] = {
            "model": model_id,
            "messages": formatted_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
        resp = requests.post(
            f"{remote_url}/api/router/v1/chat/completions",
            headers=headers,
            json=payload,
            timeout=120.0,
        )
        if resp.status_code == 402:
            raise InsufficientCreditsError(resp.json().get("detail", "Insufficient Perfient credits."))
        if resp.status_code == 429:
            raise RateLimitExceededError(
                resp.json().get("detail", "Rate limit exceeded."),
                retry_after=int(resp.headers.get("Retry-After", "60") or 60),
            )
        resp.raise_for_status()
        data = resp.json()
        choices = data.get("choices") or []
        content = str((choices[0].get("message") or {}).get("content") or "") if choices else ""
        perf = data.get("perfient") or {}
        return {
            "id": data.get("id") or str(uuid.uuid4()),
            "request_id": data.get("id") or str(uuid.uuid4()),
            "content": content,
            "model": data.get("model") or model_id,
            "upstream_model": data.get("model") or model_id,
            "provider": perf.get("provider") or "perfient-cloud",
            "region_tag": perf.get("region_tag") or "EU-Hosted",
            "billing_mode": perf.get("billing_mode") or "router",
            "usage": data.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "credits_used": perf.get("credits_used", 0),
            "balance_remaining": perf.get("balance_remaining", 0),
            "latency_ms": perf.get("latency_ms", 0),
            "sanitized": bool(apply_pii_sanitization),
        }

    def _forward_remote_stream(
        self,
        remote_url: str,
        remote_key: str,
        model_id: str,
        formatted_messages: list[dict[str, Any]],
        *,
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None,
        user_id: str,
        apply_pii_sanitization: bool,
    ) -> Iterator[dict[str, Any]]:
        headers = {"Content-Type": "application/json", "X-Perfient-User": user_id}
        if remote_key:
            headers["Authorization"] = f"Bearer {remote_key}"
        payload: dict[str, Any] = {
            "model": model_id,
            "messages": formatted_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        if tools:
            payload["tools"] = tools

        chunks_acc: list[str] = []
        final_meta: dict[str, Any] = {}
        try:
            with requests.post(
                f"{remote_url}/api/router/v1/chat/completions",
                headers=headers,
                json=payload,
                stream=True,
                timeout=120.0,
            ) as resp:
                if resp.status_code in {402, 429} or not resp.ok:
                    detail = resp.text
                    try:
                        detail = resp.json().get("detail") or detail
                    except Exception:
                        pass
                    yield {"type": "error", "message": detail, "status_code": resp.status_code}
                    return
                resp.encoding = "utf-8"
                for raw_line in resp.iter_lines(decode_unicode=False):
                    if not raw_line:
                        continue
                    line = (
                        raw_line.decode("utf-8", errors="replace")
                        if isinstance(raw_line, (bytes, bytearray))
                        else str(raw_line)
                    ).strip()
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk_data = json.loads(data_str)
                    except Exception:
                        continue
                    if "error" in chunk_data:
                        yield {
                            "type": "error",
                            "message": chunk_data["error"].get("message", "Cloud Router error"),
                            "status_code": chunk_data["error"].get("status_code", 500),
                        }
                        return
                    if chunk_data.get("perfient"):
                        final_meta = chunk_data
                    choices = chunk_data.get("choices") or []
                    if choices:
                        piece = (choices[0].get("delta") or {}).get("content") or ""
                        if piece:
                            chunks_acc.append(piece)
                            yield {"type": "chunk", "text": piece}
        except Exception as exc:
            yield {"type": "error", "message": f"Central Perfient Router error: {exc}"}
            return

        perf = final_meta.get("perfient") or {}
        yield {
            "type": "result",
            "data": {
                "request_id": final_meta.get("id") or str(uuid.uuid4()),
                "content": "".join(chunks_acc),
                "model": final_meta.get("model") or model_id,
                "upstream_model": final_meta.get("model") or model_id,
                "provider": perf.get("provider") or "perfient-cloud",
                "region_tag": perf.get("region_tag") or "EU-Hosted",
                "billing_mode": perf.get("billing_mode") or "router",
                "usage": final_meta.get("usage") or {},
                "credits_used": perf.get("credits_used", 0),
                "balance_remaining": perf.get("balance_remaining", 0),
                "sanitized": bool(apply_pii_sanitization),
                "mode": "chat",
            },
        }

    def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        system_prompt: str | None = None,
        temperature: float = 0.3,
        max_tokens: int = 4096,
        tools: list[dict[str, Any]] | None = None,
        user_id: str = "admin",
        apply_pii_sanitization: bool = True,
    ) -> dict[str, Any]:
        requested = (model or "").strip() or os.environ.get("PERFIENT_ROUTER_DEFAULT_MODEL", PERFIENT_ROUTER_DEFAULT_MODEL).strip()
        if requested in {"frontier", "cloud"}:
            requested = os.environ.get("PERFIENT_ROUTER_DEFAULT_MODEL", PERFIENT_ROUTER_DEFAULT_MODEL).strip()
        if byok_key_store.parse_byok_model(requested) is None:
            remote_target = self._remote_router_target()
            if remote_target is not None:
                formatted = self._build_messages(
                    messages,
                    system_prompt=system_prompt,
                    apply_pii_sanitization=apply_pii_sanitization,
                )
                return self._forward_remote_complete(
                    remote_target[0],
                    remote_target[1],
                    requested,
                    formatted,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    tools=tools,
                    user_id=user_id,
                    apply_pii_sanitization=apply_pii_sanitization,
                )

        request_id = str(uuid.uuid4())
        started_at = time.monotonic()
        resolved_id, router_model, spec, billing_mode, region_tag = self._resolve_target(model, user_id=user_id)
        provider_name = router_model.provider if router_model else byok_key_store.parse_byok_model(resolved_id)[0]
        formatted_messages = self._build_messages(
            messages,
            system_prompt=system_prompt,
            apply_pii_sanitization=apply_pii_sanitization,
        )

        hold_acquired = False
        try:
            hold_acquired = self._preflight(
                user_id=user_id,
                request_id=request_id,
                resolved_id=resolved_id,
                router_model=router_model,
                billing_mode=billing_mode,
            )
        except RateLimitExceededError:
            self._finalize(
                user_id=user_id,
                request_id=request_id,
                resolved_id=resolved_id,
                provider_name=provider_name,
                region_tag=region_tag,
                billing_mode=billing_mode,
                router_model=router_model,
                hold_acquired=False,
                prompt_tokens=0,
                completion_tokens=0,
                started_at=started_at,
                status="rate_limited",
            )
            raise
        except InsufficientCreditsError:
            self._finalize(
                user_id=user_id,
                request_id=request_id,
                resolved_id=resolved_id,
                provider_name=provider_name,
                region_tag=region_tag,
                billing_mode=billing_mode,
                router_model=router_model,
                hold_acquired=False,
                prompt_tokens=0,
                completion_tokens=0,
                started_at=started_at,
                status="insufficient_credits",
            )
            raise

        payload = self._build_upstream_payload(
            spec,
            formatted_messages,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=False,
            tools=tools,
        )
        try:
            resp = requests.post(spec.url, headers=spec.headers, json=payload, timeout=120.0)
            resp.raise_for_status()
            data = resp.json()
            content, prompt_tokens, completion_tokens = self._extract_sync_content_and_usage(
                spec, data, formatted_messages
            )
            credits_used, balance_remaining = self._finalize(
                user_id=user_id,
                request_id=request_id,
                resolved_id=resolved_id,
                provider_name=provider_name,
                region_tag=region_tag,
                billing_mode=billing_mode,
                router_model=router_model,
                hold_acquired=hold_acquired,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                started_at=started_at,
                status="ok",
            )
            hold_acquired = False
            latency_ms = max(0, int((time.monotonic() - started_at) * 1000))
            return {
                "id": request_id,
                "request_id": request_id,
                "content": content,
                "model": resolved_id,
                "upstream_model": spec.upstream_model,
                "provider": provider_name,
                "region_tag": region_tag,
                "billing_mode": billing_mode,
                "usage": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": prompt_tokens + completion_tokens,
                },
                "credits_used": credits_used,
                "balance_remaining": balance_remaining,
                "latency_ms": latency_ms,
                "sanitized": bool(apply_pii_sanitization),
            }
        except Exception:
            self._finalize(
                user_id=user_id,
                request_id=request_id,
                resolved_id=resolved_id,
                provider_name=provider_name,
                region_tag=region_tag,
                billing_mode=billing_mode,
                router_model=router_model,
                hold_acquired=hold_acquired,
                prompt_tokens=0,
                completion_tokens=0,
                started_at=started_at,
                status="error",
            )
            raise

    def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        system_prompt: str | None = None,
        temperature: float = 0.3,
        max_tokens: int = 4096,
        tools: list[dict[str, Any]] | None = None,
        user_id: str = "admin",
        apply_pii_sanitization: bool = True,
    ) -> Iterator[dict[str, Any]]:
        requested = (model or "").strip() or os.environ.get("PERFIENT_ROUTER_DEFAULT_MODEL", PERFIENT_ROUTER_DEFAULT_MODEL).strip()
        if requested in {"frontier", "cloud"}:
            requested = os.environ.get("PERFIENT_ROUTER_DEFAULT_MODEL", PERFIENT_ROUTER_DEFAULT_MODEL).strip()
        if byok_key_store.parse_byok_model(requested) is None:
            remote_target = self._remote_router_target()
            if remote_target is not None:
                formatted = self._build_messages(
                    messages,
                    system_prompt=system_prompt,
                    apply_pii_sanitization=apply_pii_sanitization,
                )
                yield from self._forward_remote_stream(
                    remote_target[0],
                    remote_target[1],
                    requested,
                    formatted,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    tools=tools,
                    user_id=user_id,
                    apply_pii_sanitization=apply_pii_sanitization,
                )
                return

        request_id = str(uuid.uuid4())
        started_at = time.monotonic()

        try:
            resolved_id, router_model, spec, billing_mode, region_tag = self._resolve_target(model, user_id=user_id)
        except Exception as exc:
            yield {"type": "error", "message": str(exc), "status_code": 400}
            return

        provider_name = router_model.provider if router_model else byok_key_store.parse_byok_model(resolved_id)[0]
        formatted_messages = self._build_messages(
            messages,
            system_prompt=system_prompt,
            apply_pii_sanitization=apply_pii_sanitization,
        )

        hold_acquired = False
        try:
            hold_acquired = self._preflight(
                user_id=user_id,
                request_id=request_id,
                resolved_id=resolved_id,
                router_model=router_model,
                billing_mode=billing_mode,
            )
        except RateLimitExceededError as exc:
            self._finalize(
                user_id=user_id,
                request_id=request_id,
                resolved_id=resolved_id,
                provider_name=provider_name,
                region_tag=region_tag,
                billing_mode=billing_mode,
                router_model=router_model,
                hold_acquired=False,
                prompt_tokens=0,
                completion_tokens=0,
                started_at=started_at,
                status="rate_limited",
            )
            yield {
                "type": "error",
                "message": str(exc),
                "status_code": 429,
                "retry_after": exc.retry_after,
            }
            return
        except InsufficientCreditsError as exc:
            self._finalize(
                user_id=user_id,
                request_id=request_id,
                resolved_id=resolved_id,
                provider_name=provider_name,
                region_tag=region_tag,
                billing_mode=billing_mode,
                router_model=router_model,
                hold_acquired=False,
                prompt_tokens=0,
                completion_tokens=0,
                started_at=started_at,
                status="insufficient_credits",
            )
            yield {
                "type": "error",
                "message": str(exc),
                "status_code": 402,
            }
            return

        payload = self._build_upstream_payload(
            spec,
            formatted_messages,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=True,
            tools=tools,
        )

        chunks_acc: list[str] = []
        prompt_tokens = 0
        completion_tokens = 0
        stream_ok = False

        try:
            with requests.post(spec.url, headers=spec.headers, json=payload, stream=True, timeout=120.0) as resp:
                # Fallback if an OpenAI-compatible provider rejects stream_options
                if resp.status_code == 400 and "stream_options" in payload:
                    fallback_payload = dict(payload)
                    fallback_payload.pop("stream_options", None)
                    resp.close()
                    with requests.post(
                        spec.url, headers=spec.headers, json=fallback_payload, stream=True, timeout=120.0
                    ) as retry_resp:
                        for event in self._consume_sse_stream(retry_resp, spec, chunks_acc):
                            if event["type"] == "usage":
                                prompt_tokens = event["prompt_tokens"] or prompt_tokens
                                completion_tokens = event["completion_tokens"] or completion_tokens
                            elif event["type"] == "error":
                                raise RuntimeError(event["message"])
                            else:
                                yield event
                else:
                    for event in self._consume_sse_stream(resp, spec, chunks_acc):
                        if event["type"] == "usage":
                            prompt_tokens = event["prompt_tokens"] or prompt_tokens
                            completion_tokens = event["completion_tokens"] or completion_tokens
                        elif event["type"] == "error":
                            raise RuntimeError(event["message"])
                        else:
                            yield event
            stream_ok = True
        except Exception as exc:
            self._finalize(
                user_id=user_id,
                request_id=request_id,
                resolved_id=resolved_id,
                provider_name=provider_name,
                region_tag=region_tag,
                billing_mode=billing_mode,
                router_model=router_model,
                hold_acquired=hold_acquired,
                prompt_tokens=0,
                completion_tokens=0,
                started_at=started_at,
                status="error",
            )
            hold_acquired = False
            yield {"type": "error", "message": f"Perfient Router error: {exc}"}
            return
        finally:
            if hold_acquired and not stream_ok:
                credit_ledger.release_credit_hold(request_id)

        full_text = "".join(chunks_acc)
        if prompt_tokens == 0 and formatted_messages:
            prompt_tokens = _estimate_messages_tokens(formatted_messages)
        if completion_tokens == 0 and full_text:
            completion_tokens = _estimate_tokens(full_text)

        credits_used, balance_remaining = self._finalize(
            user_id=user_id,
            request_id=request_id,
            resolved_id=resolved_id,
            provider_name=provider_name,
            region_tag=region_tag,
            billing_mode=billing_mode,
            router_model=router_model,
            hold_acquired=hold_acquired,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            started_at=started_at,
            status="ok",
        )
        yield {
            "type": "result",
            "data": {
                "request_id": request_id,
                "content": full_text,
                "model": resolved_id,
                "upstream_model": spec.upstream_model,
                "provider": provider_name,
                "region_tag": region_tag,
                "billing_mode": billing_mode,
                "usage": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": prompt_tokens + completion_tokens,
                },
                "credits_used": credits_used,
                "balance_remaining": balance_remaining,
                "sanitized": bool(apply_pii_sanitization),
                "mode": "chat",
            },
        }

    @staticmethod
    def _consume_sse_stream(
        response: requests.Response,
        spec: ProviderCallSpec,
        chunks_acc: list[str],
    ) -> Iterator[dict[str, Any]]:
        if response.status_code != 200:
            err_msg = response.text
            try:
                parsed = json.loads(err_msg)
                err_msg = parsed.get("error", {}).get("message") or parsed.get("message") or err_msg
            except Exception:
                pass
            yield {"type": "error", "message": f"HTTP {response.status_code}: {err_msg}"}
            return

        response.encoding = "utf-8"
        for raw_line in response.iter_lines(decode_unicode=False):
            if not raw_line:
                continue
            line = (
                raw_line.decode("utf-8", errors="replace")
                if isinstance(raw_line, (bytes, bytearray))
                else str(raw_line)
            ).strip()
            if not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                chunk_data = json.loads(data_str)
            except Exception:
                continue

            if spec.api_style == "anthropic":
                evt_type = chunk_data.get("type")
                if evt_type == "message_start":
                    msg_usage = (chunk_data.get("message") or {}).get("usage") or {}
                    if msg_usage.get("input_tokens"):
                        yield {
                            "type": "usage",
                            "prompt_tokens": int(msg_usage.get("input_tokens") or 0),
                            "completion_tokens": int(msg_usage.get("output_tokens") or 0),
                        }
                elif evt_type == "content_block_delta":
                    delta = chunk_data.get("delta") or {}
                    piece = delta.get("text") or ""
                    if piece:
                        chunks_acc.append(piece)
                        yield {"type": "chunk", "text": piece}
                elif evt_type == "message_delta":
                    msg_usage = chunk_data.get("usage") or {}
                    if msg_usage:
                        yield {
                            "type": "usage",
                            "prompt_tokens": int(msg_usage.get("input_tokens") or 0),
                            "completion_tokens": int(msg_usage.get("output_tokens") or 0),
                        }
            else:
                usage = chunk_data.get("usage") or {}
                if usage:
                    yield {
                        "type": "usage",
                        "prompt_tokens": int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0),
                        "completion_tokens": int(usage.get("completion_tokens") or usage.get("output_tokens") or 0),
                    }
                choices = chunk_data.get("choices") or []
                if choices:
                    delta = choices[0].get("delta") or {}
                    piece = delta.get("content") or ""
                    if piece:
                        chunks_acc.append(piece)
                        yield {"type": "chunk", "text": piece}


perfient_router = PerfientRouterService()


class PerfientRouterProvider(BaseModelProvider):
    """BaseModelProvider adapter backed by PerfientRouterService."""

    def __init__(self, default_model: str = PERFIENT_ROUTER_DEFAULT_MODEL):
        super().__init__(name="perfient-router", base_url="/api/router/v1/chat/completions", default_model=default_model)

    def is_healthy(self) -> bool:
        return model_registry.has_any_configured_provider()

    def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        system_prompt: str | None = None,
        temperature: float = 0.3,
        max_tokens: int = 4096,
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> str:
        user_id = str(kwargs.pop("user_id", "admin") or "admin")
        result = perfient_router.complete(
            messages,
            model=model or self.default_model,
            system_prompt=system_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            tools=tools,
            user_id=user_id,
        )
        return str(result.get("content") or "")

    def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        system_prompt: str | None = None,
        temperature: float = 0.3,
        max_tokens: int = 4096,
        **kwargs: Any,
    ) -> Iterator[str]:
        user_id = str(kwargs.pop("user_id", "admin") or "admin")
        for event in perfient_router.stream(
            messages,
            model=model or self.default_model,
            system_prompt=system_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            user_id=user_id,
        ):
            if event.get("type") == "chunk":
                yield str(event.get("text") or "")
            elif event.get("type") == "error":
                raise RuntimeError(event.get("message") or "Perfient Router streaming error")
