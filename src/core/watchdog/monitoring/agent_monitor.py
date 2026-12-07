"""
Agent Monitor: Aggregates agent runtime health, risk indicators, and execution posture.
"""
from __future__ import annotations
import logging
from typing import Any
from core.watchdog.identity.agent_identity import agent_identity_manager
from core.watchdog.monitoring.execution_monitor import execution_monitor
from core.watchdog.schemas import AgentLifecycleStatus

logger = logging.getLogger(__name__)


class AgentMonitor:
    """Provides aggregated monitoring records for the Watchdog Agent Monitor tab."""

    def __init__(self, identity_mgr=agent_identity_manager, exec_mgr=execution_monitor):
        self.identity_mgr = identity_mgr
        self.exec_mgr = exec_mgr

    def get_agent_overview(self) -> list[dict[str, Any]]:
        identities = self.identity_mgr.list_identities()
        active_execs = self.exec_mgr.list_active_executions()
        exec_by_agent = {e.agent_id: e for e in active_execs if e.status == AgentLifecycleStatus.RUNNING}

        result = []
        for ident in identities:
            current_exec = exec_by_agent.get(ident.agent_id)
            perms = ident.permissions
            result.append({
                "agent_id": ident.agent_id,
                "name": ident.name,
                "application_id": ident.application_id,
                "status": ident.status.value,
                "risk_score": ident.risk_score,
                "is_running": current_exec is not None,
                "current_execution_id": current_exec.execution_id if current_exec else None,
                "tools_count": len(perms.tools),
                "connectors_count": len(perms.connectors),
                "permissions_summary": {
                    "tools": perms.tools,
                    "fs_read": len(perms.filesystem.read),
                    "fs_write": len(perms.filesystem.write),
                    "shell_allowed": perms.execution.allow_shell,
                    "network_outbound": perms.network.allow_outbound,
                },
                "last_updated": ident.updated_at,
            })
        return result

    def get_agent_detail(self, agent_id: str) -> dict[str, Any] | None:
        ident = self.identity_mgr.get_identity(agent_id)
        if not ident:
            return None
        active_execs = self.exec_mgr.list_active_executions(agent_id=agent_id)
        return {
            "identity": ident.model_dump(),
            "active_executions": [e.model_dump() for e in active_execs],
        }


agent_monitor = AgentMonitor()
