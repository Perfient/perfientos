"""
Cancellation Manager: Provides cooperative and process-level execution termination and emergency stop.
"""
from __future__ import annotations
import logging
import threading
from typing import Any
from core.watchdog.audit.audit_logger import audit_logger
from core.watchdog.identity.agent_identity import agent_identity_manager
from core.watchdog.monitoring.execution_monitor import execution_monitor
from core.watchdog.schemas import AgentLifecycleStatus, SecuritySeverity

logger = logging.getLogger(__name__)


class CancellationManager:
    """Manages execution cancellation and emergency stop controls."""

    def __init__(self, exec_mgr=execution_monitor, identity_mgr=agent_identity_manager):
        self.exec_mgr = exec_mgr
        self.identity_mgr = identity_mgr
        self._lock = threading.Lock()

    def cancel_execution(self, execution_id: str, reason: str, user_id: str | None = None) -> bool:
        """Cancel a single active execution safely and idempotently."""
        with self._lock:
            return self.exec_mgr.mark_cancelled(execution_id=execution_id, reason=reason, user_id=user_id)

    def emergency_stop_all(self, user_id: str | None = "admin", reason: str = "Admin emergency kill switch triggered") -> dict[str, Any]:
        """
        Global Emergency Stop:
        Immediately flags all active executions as cancelled and suspends running agents.
        """
        with self._lock:
            active = self.exec_mgr.list_active_executions()
            cancelled_ids = []
            for exc in active:
                if exc.status == AgentLifecycleStatus.RUNNING:
                    self.exec_mgr.mark_cancelled(exc.execution_id, reason=reason, user_id=user_id)
                    cancelled_ids.append(exc.execution_id)
                    # Suspend agent
                    self.identity_mgr.set_status(exc.agent_id, AgentLifecycleStatus.SUSPENDED, reason=reason)

            logger.critical("EMERGENCY KILL SWITCH ENGAGED by user=%s: cancelled %d executions", user_id, len(cancelled_ids))
            return {
                "emergency_stop_engaged": True,
                "reason": reason,
                "cancelled_executions_count": len(cancelled_ids),
                "cancelled_execution_ids": cancelled_ids,
            }


cancellation_manager = CancellationManager()
