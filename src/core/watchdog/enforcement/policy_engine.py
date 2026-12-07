"""
Deterministic Policy Engine: Evaluates operational and security policies against execution actions.
"""
from __future__ import annotations
import logging
from typing import Any
from core.watchdog.audit.audit_logger import audit_logger
from core.watchdog.config import DEFAULT_MAX_EXECUTION_TIME_SECONDS, DEFAULT_MAX_TOOL_CALLS, MAX_RETRIES_THRESHOLD
from core.watchdog.identity.permission_manager import permission_manager
from core.watchdog.schemas import (
    ActiveExecution,
    EventCategory,
    PolicyDecision,
    SecuritySeverity,
)

logger = logging.getLogger(__name__)


class PolicyEngine:
    """Evaluates runtime actions and determines whether to allow, deny, suspend, or cancel."""

    def __init__(self, perm_mgr=permission_manager):
        self.perm_mgr = perm_mgr

    def evaluate_tool_call(
        self,
        agent_id: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        execution: ActiveExecution | None = None,
    ) -> PolicyDecision:
        # 1. Check if execution was cancelled
        if execution and execution.cancellation_requested:
            return PolicyDecision(
                allowed=False,
                reason=f"Execution '{execution.execution_id}' has been cancelled: {execution.cancellation_reason}",
                action="cancel",
                violation_category="execution_cancelled",
                severity=SecuritySeverity.CRITICAL,
            )

        # 2. Check execution limits
        if execution:
            if execution.tool_invocations_count >= DEFAULT_MAX_TOOL_CALLS:
                audit_logger.log_policy_violation(
                    agent_id=agent_id,
                    resource_or_tool=tool_name,
                    reason=f"Tool invocation limit exceeded ({execution.tool_invocations_count} >= {DEFAULT_MAX_TOOL_CALLS})",
                    execution_id=execution.execution_id,
                    severity=SecuritySeverity.HIGH,
                )
                return PolicyDecision(
                    allowed=False,
                    reason="Excessive tool invocation frequency threshold exceeded",
                    action="suspend",
                    violation_category="rate_limit_exceeded",
                    severity=SecuritySeverity.HIGH,
                )

        # 3. Check tool permissions
        decision = self.perm_mgr.check_tool_access(
            agent_id=agent_id,
            tool_name=tool_name,
            execution_id=execution.execution_id if execution else None,
        )
        if not decision.allowed:
            return decision

        # 4. Check specific tool arguments (e.g. file path args for file tools)
        args = arguments or {}
        if tool_name in {"read_file", "tool_read_file", "file_info"} and "path" in args:
            fs_decision = self.perm_mgr.check_filesystem_access(
                agent_id=agent_id,
                target_path=args["path"],
                mode="read",
                execution_id=execution.execution_id if execution else None,
            )
            if not fs_decision.allowed:
                return fs_decision

        if tool_name in {"write_file", "save_file", "tool_write_file"} and "path" in args:
            fs_decision = self.perm_mgr.check_filesystem_access(
                agent_id=agent_id,
                target_path=args["path"],
                mode="write",
                execution_id=execution.execution_id if execution else None,
            )
            if not fs_decision.allowed:
                return fs_decision

        return PolicyDecision(allowed=True, reason="Action permitted by policy", action="allow")


policy_engine = PolicyEngine()
