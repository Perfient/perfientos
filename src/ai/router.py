"""
Intelligent Model Routing and Provider Registry for PerfientOS.
"""
from __future__ import annotations

import logging
import os

from ai.byok_keys import byok_key_store
from ai.model_registry import model_registry
from ai.providers.base import BaseModelProvider
from ai.providers.openai_compatible import OpenAICompatibleProvider
from ai.providers.perfient_router import PerfientRouterProvider
from core.config import (
    CHAT_MODEL_NAME,
    GEMMA_LOGIC_MODEL,
    INFERENCE_BASE_URL,
    INFERENCE_ENGINE,
    LOCAL_ROUTER_MODEL,
    PERFIENT_ROUTER_DEFAULT_MODEL,
    QWEN_CODER_MODEL,
    QWEN_VL_MODEL,
)
from core.settings import load_settings

logger = logging.getLogger(__name__)

_LOCAL_ENGINE_PRIORITY = ("llama-cpp", "lemonade", "ollama", "vllm")


class ModelRouter:
    """Manages available model providers and routes queries across local engines and Perfient Router."""

    def __init__(self):
        from inference.lemonade import LemonadeProvider
        from inference.llama_cpp import LlamaCppProvider
        from inference.ollama import OllamaProvider
        from inference.vllm import VLLMProvider

        self._providers: dict[str, BaseModelProvider] = {
            "llama-cpp": LlamaCppProvider(),
            "lemonade": LemonadeProvider(),
            "ollama": OllamaProvider(),
            "vllm": VLLMProvider(),
        }
        if INFERENCE_BASE_URL:
            self._providers["custom"] = OpenAICompatibleProvider(
                name="custom-openai-compatible",
                base_url=INFERENCE_BASE_URL,
                default_model=CHAT_MODEL_NAME,
            )
        self._init_configured_providers()

    def _init_configured_providers(self) -> None:
        try:
            settings = load_settings()
            default_model = str(settings.get("perfient_router_model") or PERFIENT_ROUTER_DEFAULT_MODEL).strip()
            self._providers["perfient-router"] = PerfientRouterProvider(default_model=default_model)
        except Exception:
            logger.warning("Could not initialize Perfient Router provider")

    def register_provider(self, name: str, provider: BaseModelProvider) -> None:
        self._providers[name] = provider

    def get_provider(self, name: str) -> BaseModelProvider | None:
        return self._providers.get(name)

    def get_active_local_provider(self) -> BaseModelProvider:
        """Select the configured or first healthy user-installed local inference engine."""
        preferred = (os.environ.get("INFERENCE_ENGINE", INFERENCE_ENGINE) or "auto").strip().lower()
        custom_url = os.environ.get("INFERENCE_BASE_URL", INFERENCE_BASE_URL).strip().rstrip("/")
        if custom_url:
            existing = self._providers.get("custom")
            if existing and getattr(existing, "base_url", "") == custom_url:
                return existing
            custom_provider = OpenAICompatibleProvider(
                name="custom-openai-compatible",
                base_url=custom_url,
                default_model=CHAT_MODEL_NAME,
            )
            self._providers["custom"] = custom_provider
            return custom_provider

        if preferred != "auto" and preferred in self._providers:
            return self._providers[preferred]

        for name in _LOCAL_ENGINE_PRIORITY:
            provider = self._providers.get(name)
            if provider is None:
                continue
            try:
                if provider.is_healthy():
                    return provider
            except Exception:
                continue

        return (
            self._providers.get("llama-cpp")
            or self._providers.get("lemonade")
            or OpenAICompatibleProvider(name="llama-cpp", default_model=CHAT_MODEL_NAME)
        )

    def resolve_model(self, requested_model: str | None, task: str = "chat") -> tuple[BaseModelProvider, str]:
        """Resolve the target provider and physical model name based on task and user settings."""
        settings = load_settings()
        raw_req = (requested_model or "").strip()
        req = raw_req.lower()

        if req in self._providers and req != "perfient-router":
            return self._providers[req], CHAT_MODEL_NAME

        is_byok = byok_key_store.parse_byok_model(raw_req) is not None
        is_router = model_registry.is_router_model(raw_req)
        if is_byok or is_router or req in {"perfient-router", "frontier", "cloud"}:
            provider = self._providers.get("perfient-router") or PerfientRouterProvider()
            target_model = (
                raw_req
                if (is_byok or is_router)
                else str(settings.get("perfient_router_model") or PERFIENT_ROUTER_DEFAULT_MODEL).strip()
            )
            return provider, target_model

        provider = self.get_active_local_provider()

        if task == "code" or req in {"qwen-coder", "coder", "coding"}:
            return provider, QWEN_CODER_MODEL

        if task == "vision" or req in {"vision", "vl", "qwen-vl"}:
            return provider, QWEN_VL_MODEL

        if task == "logic" or req in {"logic", "reasoning", "gemma"}:
            return provider, GEMMA_LOGIC_MODEL

        if req in {"local", "smart", "user.my-local-agent-router", LOCAL_ROUTER_MODEL.lower()}:
            if task == "code":
                return provider, QWEN_CODER_MODEL
            return provider, CHAT_MODEL_NAME

        return provider, raw_req or CHAT_MODEL_NAME


# Global singleton instance
model_router = ModelRouter()
