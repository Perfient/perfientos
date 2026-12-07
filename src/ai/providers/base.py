"""
Base abstract interface for all AI model providers in PerfientOS.
"""
from __future__ import annotations
from abc import ABC, abstractmethod
from typing import Any, Iterator


class BaseModelProvider(ABC):
    """Abstract interface for local and external LLM/vision/embedding providers."""

    def __init__(self, name: str, base_url: str = "", api_key: str = "", default_model: str = ""):
        self.name = name
        self.base_url = base_url.rstrip("/") if base_url else ""
        self.api_key = api_key
        self.default_model = default_model

    @abstractmethod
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
        """Run standard synchronous completion and return text response."""
        pass

    @abstractmethod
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
        """Stream completion tokens as an iterator."""
        pass

    @abstractmethod
    def is_healthy(self) -> bool:
        """Check provider connectivity and readiness."""
        pass
