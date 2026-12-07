"""
Intelligent Model Routing and Provider Registry for PerfientOS.
"""
from __future__ import annotations

import logging
import os

from ai.providers.base import BaseModelProvider
from ai.providers.openai_compatible import OpenAICompatibleProvider
from ai.providers.openrouter import OpenRouterProvider
from core.config import (
    CHAT_MODEL_NAME,
    GEMMA_LOGIC_MODEL,
    INFERENCE_BASE_URL,
    INFERENCE_ENGINE,
    LOCAL_ROUTER_MODEL,
    OPENROUTER_DEFAULT_MODEL,
    QWEN_CODER_MODEL,
    QWEN_VL_MODEL,
)
from core.settings import load_settings

logger = logging.getLogger(__name__)

_LOCAL_ENGINE_PRIORITY = ("llama-cpp", "lemonade", "ollama", "vllm")


class ModelRouter:
    """Manages available model providers and routes queries across user-installed engines."""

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
            openrouter_key = settings.get("openrouter_api_key", "").strip()
            if openrouter_key:
                self._providers["openrouter"] = OpenRouterProvider(api_key=openrouter_key)
        except Exception:
            logger.warning("Could not load configured providers from settings")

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
        req = (requested_model or "").lower().strip()

        # Explicit provider hint (e.g. "llama-cpp", "ollama", "vllm", "lemonade")
        if req in self._providers and req != "openrouter":
            return self._providers[req], CHAT_MODEL_NAME

        # Frontier cloud model request
        if req.startswith(("anthropic/", "openai/", "meta-llama/", "google/", "openrouter/")) or req in {"frontier", "cloud"}:
            openrouter_key = settings.get("openrouter_api_key", "").strip()
            if openrouter_key:
                provider = self._providers.get("openrouter") or OpenRouterProvider(api_key=openrouter_key)
                target_model = (
                    requested_model
                    if requested_model not in {"frontier", "cloud"}
                    else settings.get("openrouter_model", OPENROUTER_DEFAULT_MODEL)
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

        return provider, requested_model or CHAT_MODEL_NAME


# Global singleton instance
model_router = ModelRouter()
