"""
Execution Controller: Intercepts tool calls, enforces policy, and manages execution lifecycle.
"""
from __future__ import annotations
import logging
from typing import Any, Callable
from core.watchdog.audit.audit_logger import audit_logger
from core.watchdog.enforcement.cancellation_manager import cancellation_manager
from core.watchdog.enforcement.policy_engine import policy_engine
from core.watchdog.identity.agent_identity import agent_identity_manager
from core.watchdog.monitoring.execution_monitor import execution_monitor
from core.watchdog.schemas import (
    ActiveExecution,
    AgentLifecycleStatus,
    EventCategory,
    PolicyDecision,
    SecuritySeverity,
)

logger = logging.getLogger(__name__)


class ExecutionController:
    """Active policy interceptor and tool execution coordinator."""

    def __init__(
        self,
        engine=policy_engine,
        exec_mon=execution_monitor,
        cancel_mgr=cancellation_manager,
    ):
        self.engine = engine
        self.exec_mon = exec_mon
        self.cancel_mgr = cancel_mgr

    def intercept_and_execute(
        self,
        agent_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        tool_fn: Callable[..., Any],
        execution_id: str | None = None,
    ) -> dict[str, Any]:
        """
        Policy pre-check -> Execution -> Telemetry recording -> Return result.
        """
        exec_record: ActiveExecution | None = None
        if execution_id:
            exec_record = self.exec_mon.get_execution(execution_id)

        # 1. Deterministic Policy Evaluation
        decision: PolicyDecision = self.engine.evaluate_tool_call(
            agent_id=agent_id,
            tool_name=tool_name,
            arguments=arguments,
            execution=exec_record,
        )

        if not decision.allowed:
            outcome = "blocked"
            if exec_record:
                self.exec_mon.record_tool_call(
                    execution_id=execution_id,
                    tool_name=tool_name,
                    arguments=arguments,
                    outcome=outcome,
                )
            return {
                "error": f"Watchdog policy blocked action: {decision.reason}",
                "policy_decision": decision.model_dump(),
                "blocked": True,
            }

        # 2. Execute underlying tool safely
        try:
            result = tool_fn(**arguments)
            outcome = "success"
        except Exception as exc:
            result = {"error": str(exc)}
            outcome = "failed"

        # 3. Record telemetry and audit
        if execution_id:
            self.exec_mon.record_tool_call(
                execution_id=execution_id,
                tool_name=tool_name,
                arguments=arguments,
                outcome=outcome,
            )

        audit_logger.log(
            category=EventCategory.TOOL_INVOCATION,
            agent_id=agent_id,
            execution_id=execution_id,
            resource_or_tool=tool_name,
            action_attempted=f"Invoke tool {tool_name}",
            policy_decision="allow",
            execution_outcome=outcome,
            details={"tool": tool_name},
        )

        return result if isinstance(result, dict) else {"result": result}


execution_controller = ExecutionController()
