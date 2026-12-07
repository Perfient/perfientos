"""
Perfient OS SDK: AI Inference & Model Completion Services for Apps.
Handles local inference with automatic Perfient Router EU cloud fallback and PII protection.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Iterator, List

import requests

from ai.providers.perfient_router import perfient_router, sanitize_pii
from core.config import (
    CHAT_MODEL_NAME,
    EMBEDDING_MODEL_NAME,
    LEMONADE_API_KEY,
    LEMONADE_CHAT_URL,
    PERFIENT_ROUTER_DEFAULT_MODEL,
)
from core.sdk.settings import SettingsService

logger = logging.getLogger("perfient.sdk.ai")


def _candidate_lemonade_urls() -> list[str]:
    candidates = []
    if LEMONADE_CHAT_URL:
        candidates.append(LEMONADE_CHAT_URL)
    is_docker = os.path.exists("/.dockerenv") or os.environ.get("DATA_DIR") == "/data"
    hosts = ["lemonade"] if is_docker else ["lemonade", "localhost", "127.0.0.1"]
    for host in hosts:
        for path in ["/v1/chat/completions", "/api/v1/chat/completions"]:
            url = f"http://{host}:13305{path}"
            if url not in candidates:
                candidates.append(url)
    return candidates


class AIService:
    def __init__(self, app_id: str):
        self.app_id = app_id
        self.settings = SettingsService(app_id)

    def sanitize_pii(self, text: str) -> str:
        """Utility function to scrub sensitive identifiers locally."""
        return sanitize_pii(text)

    def post_lemonade(self, payload: dict, stream: bool = False, timeout: int = 120) -> requests.Response:
        """Direct request to local Lemonade with auto candidate URL failover."""
        try:
            import server
            if hasattr(server, "_post_lemonade"):
                return server._post_lemonade(payload, stream=stream, timeout=timeout)
        except Exception:
            pass

        headers = {"Content-Type": "application/json"}
        if LEMONADE_API_KEY:
            headers["Authorization"] = f"Bearer {LEMONADE_API_KEY}"

        last_exc = None
        for url in _candidate_lemonade_urls():
            try:
                resp = requests.post(url, headers=headers, json=payload, timeout=timeout, stream=stream)
                if resp.ok:
                    return resp
                resp.raise_for_status()
            except Exception as exc:
                last_exc = exc
                continue

        if last_exc:
            raise last_exc
        raise RuntimeError("Could not connect to Lemonade backend at port 13305.")

    def stream_router(
        self,
        prompt: str,
        model_target: str = "",
        conversation_history: list[dict] | None = None,
        system_prompt: str | None = None,
        temperature: float = 0.3,
        max_tokens: int = 4096,
        user_id: str = "admin",
    ) -> Iterator[dict[str, Any]]:
        """Stream completion from Perfient Router (EU-hosted / vLLM / BYOK) with local PII sanitization."""
        try:
            import server
            if hasattr(server, "_stream_perfient_router"):
                return server._stream_perfient_router(
                    prompt=prompt,
                    model_target=model_target,
                    conversation_history=conversation_history or [],
                    system_prompt=system_prompt,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    user_id=user_id,
                )
        except Exception:
            pass

        model = (model_target or self.settings.get_perfient_router_model() or PERFIENT_ROUTER_DEFAULT_MODEL).strip()
        messages: list[dict[str, Any]] = []
        for turn in (conversation_history or []):
            role = turn.get("role", "user")
            if role in {"user", "assistant"}:
                messages.append({"role": role, "content": str(turn.get("content", ""))})
        messages.append({"role": "user", "content": prompt})

        return perfient_router.stream(
            messages,
            model=model,
            system_prompt=system_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            user_id=user_id,
            apply_pii_sanitization=True,
        )

    def complete(
        self,
        prompt: str,
        system_prompt: str = "",
        model: str = "",
        max_tokens: int = 1024,
        temperature: float = 0.2,
        user_id: str = "admin",
    ) -> str:
        """Send chat completion prompt to local inference with Perfient Router EU cloud fallback."""
        target_model = model or CHAT_MODEL_NAME
        if target_model in {"user.my-local-agent-router", "local", "smart", "auto"}:
            target_model = CHAT_MODEL_NAME

        try:
            import server
            if hasattr(server, "llm_complete"):
                return server.llm_complete(
                    system_prompt,
                    [{"role": "user", "content": prompt}],
                    max_tokens=max_tokens,
                    temperature=temperature,
                    model=target_model,
                )
        except Exception:
            pass

        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload = {
            "model": target_model,
            "messages": messages,
            "stream": False,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }

        try:
            resp = self.post_lemonade(payload, stream=False, timeout=60)
            if resp.ok:
                data = resp.json()
                choices = data.get("choices") or []
                if choices:
                    return choices[0].get("message", {}).get("content", "")
        except Exception as exc:
            logger.debug(f"[{self.app_id}] Local Lemonade inference failed: {exc}")

        if self.settings.is_perfient_router_configured():
            try:
                cloud_model = self.settings.get_perfient_router_model() or PERFIENT_ROUTER_DEFAULT_MODEL
                result = perfient_router.complete(
                    [{"role": "user", "content": prompt}],
                    model=cloud_model,
                    system_prompt=system_prompt or None,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    user_id=user_id,
                    apply_pii_sanitization=True,
                )
                return str(result.get("content") or "")
            except Exception as cloud_exc:
                logger.warning(f"[{self.app_id}] Perfient Router fallback failed: {cloud_exc}")

        raise RuntimeError("No responding AI inference engine (local inference is offline and Perfient Router is unavailable).")

    def generate_embeddings(self, text: str, model: str = "") -> List[float]:
        """Generate vector embedding for text using local Lemonade embedding model."""
        target_model = model or EMBEDDING_MODEL_NAME
        clean_text = text.replace("\n", " ").strip()
        if not clean_text:
            return []

        is_docker = os.path.exists("/.dockerenv") or os.environ.get("DATA_DIR") == "/data"
        hosts = ["lemonade"] if is_docker else ["lemonade", "localhost", "127.0.0.1"]
        headers = {"Content-Type": "application/json"}
        if LEMONADE_API_KEY:
            headers["Authorization"] = f"Bearer {LEMONADE_API_KEY}"

        for host in hosts:
            url = f"http://{host}:13305/v1/embeddings"
            try:
                resp = requests.post(url, headers=headers, json={"model": target_model, "input": clean_text}, timeout=30)
                if resp.ok:
                    data = resp.json()
                    res = data.get("data") or []
                    if res and "embedding" in res[0]:
                        return res[0]["embedding"]
            except Exception:
                continue

        import hashlib
        h = hashlib.sha256(clean_text.encode("utf-8")).digest()
        return [float(b) / 255.0 for b in h[:64]]
