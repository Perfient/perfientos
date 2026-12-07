"""
OpenRouter provider for frontier and external cloud LLMs.
"""
from __future__ import annotations
import json
import logging
from typing import Any, Iterator
import requests

from ai.providers.base import BaseModelProvider
from core.config import (
    OPENROUTER_API_URL,
    OPENROUTER_DEFAULT_MODEL,
)

logger = logging.getLogger(__name__)


class OpenRouterProvider(BaseModelProvider):
    def __init__(
        self,
        base_url: str = OPENROUTER_API_URL,
        api_key: str = "",
        default_model: str = OPENROUTER_DEFAULT_MODEL,
    ):
        super().__init__(name="openrouter", base_url=base_url, api_key=api_key, default_model=default_model)

    def is_healthy(self) -> bool:
        return bool(self.api_key)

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
        if not self.api_key:
            raise ValueError("OpenRouter API key is not configured.")

        all_messages = []
        if system_prompt:
            all_messages.append({"role": "system", "content": system_prompt})
        all_messages.extend(messages)

        payload: dict[str, Any] = {
            "model": model or self.default_model,
            "messages": all_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "HTTP-Referer": "https://perfient.com",
            "X-Title": "PerfientOS Private AI",
            "Content-Type": "application/json",
        }

        res = requests.post(self.base_url, json=payload, headers=headers, timeout=120)
        res.raise_for_status()
        data = res.json()
        choices = data.get("choices", [])
        if choices:
            return choices[0].get("message", {}).get("content", "") or ""
        return ""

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
        if not self.api_key:
            raise ValueError("OpenRouter API key is not configured.")

        all_messages = []
        if system_prompt:
            all_messages.append({"role": "system", "content": system_prompt})
        all_messages.extend(messages)

        payload: dict[str, Any] = {
            "model": model or self.default_model,
            "messages": all_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "HTTP-Referer": "https://perfient.com",
            "X-Title": "PerfientOS Private AI",
            "Content-Type": "application/json",
        }

        with requests.post(self.base_url, json=payload, headers=headers, stream=True, timeout=120) as res:
            res.raise_for_status()
            for line in res.iter_lines(decode_unicode=True):
                if not line:
                    continue
                if line.startswith("data: "):
                    data_str = line[6:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                        delta = chunk.get("choices", [{}])[0].get("delta", {})
                        content = delta.get("content", "")
                        if content:
                            yield content
                    except Exception:
                        continue
