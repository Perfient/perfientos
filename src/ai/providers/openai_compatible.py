"""
OpenAI-compatible generic provider for Ollama, vLLM, LocalAI, and cloud services.
"""
from __future__ import annotations
import json
import logging
from typing import Any, Iterator
import requests

from ai.providers.base import BaseModelProvider

logger = logging.getLogger(__name__)


class OpenAICompatibleProvider(BaseModelProvider):
    """Universal provider for any standard /v1/chat/completions endpoint."""

    def __init__(
        self,
        name: str = "openai-compatible",
        base_url: str = "http://localhost:11434/v1/chat/completions",
        api_key: str = "",
        default_model: str = "llama3.3",
    ):
        super().__init__(name=name, base_url=base_url, api_key=api_key, default_model=default_model)

    def is_healthy(self) -> bool:
        try:
            # Check host connectivity
            check_url = self.base_url.rsplit("/chat/completions", 1)[0] + "/models"
            headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
            res = requests.get(check_url, headers=headers, timeout=3)
            return res.status_code == 200
        except Exception:
            return False

    def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        system_prompt: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 2048,
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> str:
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
        if tools:
            payload["tools"] = tools

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        res = requests.post(self.base_url, json=payload, headers=headers, timeout=180)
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
        temperature: float = 0.2,
        max_tokens: int = 2048,
        **kwargs: Any,
    ) -> Iterator[str]:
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

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        with requests.post(self.base_url, json=payload, headers=headers, stream=True, timeout=180) as res:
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
