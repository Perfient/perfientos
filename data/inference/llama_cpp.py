"""
llama.cpp OpenAI-compatible local inference provider (MIT).
"""
from __future__ import annotations

import requests

from ai.providers.openai_compatible import OpenAICompatibleProvider
from core.config import CHAT_MODEL_NAME, LLAMA_CPP_URL


class LlamaCppProvider(OpenAICompatibleProvider):
    """Connects to a user-installed llama.cpp HTTP server (`llama-server`)."""

    def __init__(
        self,
        base_url: str = LLAMA_CPP_URL,
        api_key: str = "",
        default_model: str = CHAT_MODEL_NAME,
    ):
        super().__init__(name="llama-cpp", base_url=base_url, api_key=api_key, default_model=default_model)

    def is_healthy(self) -> bool:
        try:
            origin = self.base_url.split("/v1", 1)[0].rstrip("/")
            res = requests.get(f"{origin}/health", timeout=2)
            if res.status_code == 200:
                return True
        except Exception:
            pass
        return super().is_healthy()
