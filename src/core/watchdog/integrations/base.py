"""
Base adapter and schema definitions for external security frameworks.
"""
from __future__ import annotations
from abc import ABC, abstractmethod
from enum import Enum
from typing import Any
from pydantic import BaseModel, Field
from core.watchdog.schemas import SecurityFinding


class FrameworkKind(str, Enum):
    RUNTIME_GUARDRAIL = "runtime_guardrail"
    RED_TEAMING = "red_teaming"
    AGENTIC_BENCHMARK = "agentic_benchmark"
    POLICY_TAXONOMY = "policy_taxonomy"


class FrameworkStatus(str, Enum):
    AVAILABLE = "available"
    IMPORTED = "imported"
    ENABLED = "enabled"
    DISABLED = "disabled"


class FrameworkMetadata(BaseModel):
    id: str
    name: str
    kind: FrameworkKind
    version: str
    license: str
    repository_url: str
    description: str
    capabilities: list[str] = Field(default_factory=list)
    supported_targets: list[str] = Field(default_factory=list)
    status: FrameworkStatus = FrameworkStatus.AVAILABLE
    requires_isolation: bool = True
    last_run_timestamp: float | None = None


class BaseFrameworkAdapter(ABC):
    """Abstract interface for external security tool adapters."""

    @abstractmethod
    def get_metadata(self) -> FrameworkMetadata:
        """Returns standard metadata and capability matrix."""
        pass

    @abstractmethod
    def run_assessment(self, target_id: str, options: dict[str, Any] | None = None) -> list[SecurityFinding]:
        """
        Executes security assessment in an isolated environment and returns normalized findings.
        """
        pass
