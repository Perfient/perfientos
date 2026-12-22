"""
Workflow data models and state representations for PerfientOS.
"""
from __future__ import annotations
from enum import Enum
from typing import Any
from pydantic import BaseModel, Field, field_validator


class StepType(str, Enum):
    MODEL = "model"
    TOOL = "tool"
    CONDITION = "condition"
    APPROVAL = "approval"
    WEBHOOK = "webhook"
    PYTHON = "python"


class ExecutionStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class WorkflowStep(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    type: StepType
    config: dict[str, Any] = Field(default_factory=dict)
    next_step: str | None = None
    on_failure: str | None = None
    retries: int = 0
    timeout_seconds: int = 60


class WorkflowDefinition(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    description: str = ""
    category: str = "General"
    enabled: bool = True
    trigger_type: str = "manual"  # manual | scheduled | event
    schedule: str = ""  # cron expression or human string e.g. "0 9 * * *"
    event_trigger: str = ""  # e.g. file_uploaded | document_scanned | ticket_created
    default_inputs: dict[str, Any] = Field(default_factory=dict)
    output_destination: dict[str, Any] = Field(default_factory=dict)
    steps: list[WorkflowStep] = Field(default_factory=list)
    initial_step: str | None = None

    @field_validator("schedule", "event_trigger", "description", "category", "trigger_type", mode="before")
    @classmethod
    def _coerce_none_to_empty_str(cls, value: Any) -> str:
        if value is None:
            return ""
        return str(value)


class StepExecutionResult(BaseModel):
    step_id: str
    status: ExecutionStatus
    started_at: float
    completed_at: float | None = None
    output: Any = None
    error: str | None = None


class WorkflowExecutionRecord(BaseModel):
    execution_id: str
    workflow_id: str
    status: ExecutionStatus
    inputs: dict[str, Any] = Field(default_factory=dict)
    outputs: dict[str, Any] = Field(default_factory=dict)
    current_step_id: str | None = None
    step_results: dict[str, StepExecutionResult] = Field(default_factory=dict)
    started_at: float
    completed_at: float | None = None
    error: str | None = None
    requires_approval_step: str | None = None
    chat_id: str | None = None
