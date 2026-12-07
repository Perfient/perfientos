"""
Execution Monitor: Tracks active agent and workflow executions in real-time.
"""
from __future__ import annotations
import logging
import threading
import time
from typing import Any
from core.watchdog.audit.audit_logger import audit_logger
from core.watchdog.schemas import (
    ActiveExecution,
    AgentLifecycleStatus,
    EventCategory,
    SecuritySeverity,
)

logger = logging.getLogger(__name__)


class ExecutionMonitor:
    """Thread-safe in-memory and telemetry registry of currently active executions."""

    def __init__(self):
        self._lock = threading.Lock()
        self._executions: dict[str, ActiveExecution] = {}

    def start_execution(
        self,
        agent_id: str,
        application_id: str = "core",
        user_id: str | None = None,
        execution_id: str | None = None,
    ) -> ActiveExecution:
        with self._lock:
            record = ActiveExecution(
                execution_id=execution_id or ActiveExecution(agent_id=agent_id).execution_id,
                agent_id=agent_id,
                application_id=application_id,
                user_id=user_id,
                started_at=time.time(),
                status=AgentLifecycleStatus.RUNNING,
            )
            self._executions[record.execution_id] = record

        audit_logger.log(
            category=EventCategory.AGENT_LIFECYCLE,
            action_attempted="Start agent execution",
            agent_id=agent_id,
            app_id=application_id,
            user_id=user_id,
            execution_id=record.execution_id,
            details={"status": record.status.value},
        )
        return record

    def get_execution(self, execution_id: str) -> ActiveExecution | None:
        with self._lock:
            return self._executions.get(execution_id)

    def list_active_executions(self, agent_id: str | None = None) -> list[ActiveExecution]:
        with self._lock:
            executions = list(self._executions.values())
        if agent_id:
            executions = [e for e in executions if e.agent_id == agent_id]
        return sorted(executions, key=lambda x: x.started_at, reverse=True)

    def record_tool_call(
        self,
        execution_id: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        outcome: str = "success",
    ) -> None:
        with self._lock:
            execution = self._executions.get(execution_id)
            if not execution:
                return
            execution.tool_invocations_count += 1
            execution.recent_tools.append({
                "tool": tool_name,
                "timestamp": time.time(),
                "outcome": outcome,
            })
            if len(execution.recent_tools) > 20:
                execution.recent_tools.pop(0)

    def complete_execution(self, execution_id: str, outcome: str = "success") -> None:
        with self._lock:
            execution = self._executions.get(execution_id)
            if not execution:
                return
            execution.status = AgentLifecycleStatus.COMPLETED if outcome == "success" else AgentLifecycleStatus.FAILED

        audit_logger.log(
            category=EventCategory.AGENT_LIFECYCLE,
            action_attempted="Complete agent execution",
            agent_id=execution.agent_id,
            app_id=execution.application_id,
            execution_id=execution_id,
            execution_outcome=outcome,
            details={"duration_seconds": round(time.time() - execution.started_at, 2)},
        )

    def mark_cancelled(self, execution_id: str, reason: str, user_id: str | None = None) -> bool:
        with self._lock:
            execution = self._executions.get(execution_id)
            if not execution:
                return False
            execution.cancellation_requested = True
            execution.cancellation_reason = reason
            execution.status = AgentLifecycleStatus.CANCELLED
            execution.interventions.append({
                "type": "cancellation",
                "reason": reason,
                "user_id": user_id,
                "timestamp": time.time(),
            })

        audit_logger.log_intervention(
            execution_id=execution_id,
            agent_id=execution.agent_id,
            intervention_type="EMERGENCY_CANCEL",
            reason=reason,
            user_id=user_id,
        )
        return True


execution_monitor = ExecutionMonitor()
