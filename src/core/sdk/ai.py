"""
Perfient OS SDK: AI Inference & Model Completion Services for Apps.
Handles local Lemonade inference with automatic OpenRouter cloud fallback and PII protection.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Dict, Iterator, List, Optional
import requests

from core.config import (
    CHAT_MODEL_NAME,
    EMBEDDING_MODEL_NAME,
    LEMONADE_API_KEY,
    LEMONADE_CHAT_URL,
    OPENROUTER_API_URL,
    OPENROUTER_DEFAULT_MODEL,
)
from core.sdk.settings import SettingsService

logger = logging.getLogger("perfient.sdk.ai")


# Local PII sanitization regexes for cloud safety
_PII_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b")
_PII_PHONE = re.compile(r"\b(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b")
_PII_CARD = re.compile(r"\b(?:\d{4}[-\s]?){3}\d{4}\b")
_PII_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_PII_IP = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")


def sanitize_pii(text: str) -> str:
    """Strip personal identifiers locally before dispatching to external cloud."""
    if not text or not isinstance(text, str):
        return text or ""
    t = _PII_EMAIL.sub("[REDACTED_EMAIL]", text)
    t = _PII_PHONE.sub("[REDACTED_PHONE]", t)
    t = _PII_CARD.sub("[REDACTED_CARD]", t)
    t = _PII_SSN.sub("[REDACTED_SSN]", t)
    t = _PII_IP.sub("[REDACTED_IP]", t)
    return t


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
        # Check if server._post_lemonade is present or patched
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

    def stream_openrouter(
        self,
        prompt: str,
        model_target: str = "",
        conversation_history: list[dict] | None = None,
        system_prompt: str | None = None,
        temperature: float = 0.3,
        max_tokens: int = 4096,
        api_key: str = "",
    ) -> Iterator[dict]:
        """Stream completion from OpenRouter with local PII sanitization."""
        # Check if server._stream_frontier_openrouter is present or patched
        try:
            import server
            if hasattr(server, "_stream_frontier_openrouter"):
                return server._stream_frontier_openrouter(
                    prompt=prompt,
                    model_target=model_target,
                    conversation_history=conversation_history or [],
                    system_prompt=system_prompt,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    api_key=api_key,
                )
        except Exception:
            pass

        key = api_key or self.settings.get_openrouter_api_key()
        if not key or key == "••••••••":
            yield {"type": "error", "message": "OpenRouter API key is not configured in Settings."}
            return

        model = model_target or self.settings.get_openrouter_model() or OPENROUTER_DEFAULT_MODEL
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        for turn in (conversation_history or []):
            role = turn.get("role", "user")
            if role in {"user", "assistant"}:
                content = sanitize_pii(str(turn.get("content", ""))) if role == "user" else str(turn.get("content", ""))
                messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": sanitize_pii(prompt)})

        payload = {
            "model": model,
            "messages": messages,
            "stream": True,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        headers = {
            "Authorization": f"Bearer {key}",
            "HTTP-Referer": "https://perfient.com",
            "X-Title": f"Perfient App: {self.app_id}",
            "Content-Type": "application/json",
        }
        try:
            with requests.post(OPENROUTER_API_URL, headers=headers, json=payload, stream=True, timeout=120.0) as resp:
                if resp.status_code != 200:
                    yield {"type": "error", "message": f"OpenRouter HTTP {resp.status_code}: {resp.text}"}
                    return
                for line in resp.iter_lines(decode_unicode=True):
                    if not line:
                        continue
                    line = line.strip()
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                        delta = chunk.get("choices", [{}])[0].get("delta", {})
                        piece = delta.get("content") or ""
                        if piece:
                            yield {"type": "chunk", "text": piece}
                    except Exception:
                        continue
        except Exception as exc:
            yield {"type": "error", "message": str(exc)}

    def complete(
        self,
        prompt: str,
        system_prompt: str = "",
        model: str = "",
        max_tokens: int = 1024,
        temperature: float = 0.2,
    ) -> str:
        """Send chat completion prompt to local Lemonade with OpenRouter cloud fallback."""
        target_model = model or CHAT_MODEL_NAME
        if target_model in {"user.my-local-agent-router", "local", "smart", "auto"}:
            target_model = CHAT_MODEL_NAME

        # If server.llm_complete is present or patched, delegate to it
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

        # 1. Try local Lemonade
        try:
            resp = self.post_lemonade(payload, stream=False, timeout=60)
            if resp.ok:
                data = resp.json()
                choices = data.get("choices") or []
                if choices:
                    return choices[0].get("message", {}).get("content", "")
        except Exception as exc:
            logger.debug(f"[{self.app_id}] Local Lemonade inference failed: {exc}")

        # 2. Try OpenRouter cloud fallback
        openrouter_key = self.settings.get_openrouter_api_key()
        if openrouter_key and openrouter_key != "••••••••":
            try:
                cloud_model = self.settings.get_openrouter_model() or OPENROUTER_DEFAULT_MODEL
                sanitized_messages = []
                if system_prompt:
                    sanitized_messages.append({"role": "system", "content": system_prompt})
                sanitized_messages.append({"role": "user", "content": sanitize_pii(prompt)})

                cloud_payload = {
                    "model": cloud_model,
                    "messages": sanitized_messages,
                    "stream": False,
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                }
                cloud_headers = {
                    "Authorization": f"Bearer {openrouter_key}",
                    "HTTP-Referer": "https://perfient.com",
                    "X-Title": f"Perfient App: {self.app_id}",
                    "Content-Type": "application/json",
                }
                resp = requests.post(OPENROUTER_API_URL, headers=cloud_headers, json=cloud_payload, timeout=90)
                if resp.ok:
                    data = resp.json()
                    choices = data.get("choices") or []
                    if choices:
                        return choices[0].get("message", {}).get("content", "")
            except Exception as cloud_exc:
                logger.warning(f"[{self.app_id}] OpenRouter cloud fallback failed: {cloud_exc}")

        raise RuntimeError("No responding AI inference engine (local Lemonade is offline and no active OpenRouter key).")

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

        # Deterministic lightweight fallback embedding if local model is offline
        import hashlib
        h = hashlib.sha256(clean_text.encode("utf-8")).digest()
        return [float(b) / 255.0 for b in h[:64]]
