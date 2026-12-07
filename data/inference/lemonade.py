"""
Lemonade Server / llama.cpp high-performance local inference provider.
"""
from __future__ import annotations
import json
import logging
from typing import Any, Iterator
import requests

from ai.providers.base import BaseModelProvider
from core.config import (
    CHAT_MODEL_NAME,
    LEMONADE_API_KEY,
    LEMONADE_CHAT_URL,
)

logger = logging.getLogger(__name__)


class LemonadeProvider(BaseModelProvider):
    def __init__(
        self,
        base_url: str = LEMONADE_CHAT_URL,
        api_key: str = LEMONADE_API_KEY,
        default_model: str = CHAT_MODEL_NAME,
    ):
        super().__init__(name="lemonade", base_url=base_url, api_key=api_key, default_model=default_model)

    def is_healthy(self) -> bool:
        """
        Check if the Lemonade inference engine is reachable and accepting requests.
        Probes standard endpoints:
        - /v1/models (OpenAI-compatible models catalog, standard on Lemonade)
        - /live and /health (llama.cpp server health endpoints at origin)
        Checks candidate hostnames (configured host, lemonade, 127.0.0.1, localhost) to
        support both containerized Docker networks and host networking on the appliance.
        """
        from urllib.parse import urlparse

        headers = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        parsed = urlparse(self.base_url)
        port = f":{parsed.port}" if parsed.port else ":13305"
        scheme = parsed.scheme or "http"

        candidate_hosts = []
        if parsed.hostname:
            candidate_hosts.append(parsed.hostname)
        for h in ["lemonade", "127.0.0.1", "localhost", "host.docker.internal"]:
            if h not in candidate_hosts:
                candidate_hosts.append(h)

        check_paths = ["/v1/models", "/live", "/health"]

        for host in candidate_hosts:
            origin = f"{scheme}://{host}{port}"
            for path in check_paths:
                url = f"{origin}{path}"
                try:
                    res = requests.get(url, headers=headers, timeout=1.5)
                    if res.status_code == 200:
                        return True
                except Exception:
                    continue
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

        res = requests.post(self.base_url, json=payload, headers=headers, timeout=300)
        res.raise_for_status()
        data = res.json()
        choices = data.get("choices", [])
        if choices:
            msg = choices[0].get("message", {})
            return msg.get("content", "") or ""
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

        with requests.post(self.base_url, json=payload, headers=headers, stream=True, timeout=300) as res:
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
