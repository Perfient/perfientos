"""
AI abstraction layer for PerfientOS: Providers, Model Routing, and Generation.
"""
import core.config as _core_config  # noqa: F401
from ai.providers.base import BaseModelProvider
from ai.providers.openai_compatible import OpenAICompatibleProvider
from ai.providers.openrouter import OpenRouterProvider
from ai.router import ModelRouter, model_router
from inference.lemonade import LemonadeProvider
from inference.llama_cpp import LlamaCppProvider
from inference.ollama import OllamaProvider
from inference.vllm import VLLMProvider

__all__ = [
    "BaseModelProvider",
    "LlamaCppProvider",
    "LemonadeProvider",
    "OllamaProvider",
    "VLLMProvider",
    "OpenAICompatibleProvider",
    "OpenRouterProvider",
    "ModelRouter",
    "model_router",
]
