"""
Watchdog Master Service: Central coordination point for security, governance, and runtime protection.
"""
from __future__ import annotations
import logging
from typing import Any
from core.watchdog.audit.audit_logger import audit_logger
from core.watchdog.audit.event_store import event_store
from core.watchdog.enforcement.cancellation_manager import cancellation_manager
from core.watchdog.enforcement.execution_controller import execution_controller
from core.watchdog.enforcement.policy_engine import policy_engine
from core.watchdog.identity.agent_identity import agent_identity_manager
from core.watchdog.identity.credential_manager import credential_broker
from core.watchdog.identity.permission_manager import permission_manager
from core.watchdog.integrations.registry import framework_registry
from core.watchdog.monitoring.agent_monitor import agent_monitor
from core.watchdog.monitoring.execution_monitor import execution_monitor
from core.watchdog.schemas import AgentPermissions, FilesystemScope, NetworkScope
from core.watchdog.security.dependency_scanner import dependency_scanner
from core.watchdog.security.risk_engine import risk_engine
from core.watchdog.security.vulnerability_manager import vulnerability_manager

logger = logging.getLogger(__name__)


class WatchdogService:
    """Master facade for Perfient Watchdog Subsystem."""

    def __init__(self):
        self.audit = audit_logger
        self.events = event_store
        self.identities = agent_identity_manager
        self.permissions = permission_manager
        self.credentials = credential_broker
        self.policy = policy_engine
        self.cancellation = cancellation_manager
        self.controller = execution_controller
        self.agent_mon = agent_monitor
        self.exec_mon = execution_monitor
        self.vulnerabilities = vulnerability_manager
        self.dependencies = dependency_scanner
        self.risk = risk_engine
        self.frameworks = framework_registry

    def sync_system_agents(self, agents_map: dict[str, Any]) -> None:
        """
        Synchronize system and app-loaded agents into Watchdog's first-class AgentIdentity store.
        Ensures least-privilege policies and unique identity records are initialized.
        """
        for agent_id, agent_data in agents_map.items():
            existing = self.identities.get_identity(agent_id)
            tools = list(agent_data.get("tools") or [])
            app_source = agent_data.get("source_app", "core")

            if not existing:
                # Default scoped permissions
                perms = AgentPermissions(
                    tools=tools,
                    connectors=[],
                    models=["*"],
                    filesystem=FilesystemScope(
                        read=["/data", "/app-data"],
                        write=[f"/data/agent-output/{agent_id}", f"/app-data/{app_source}"]
                    ),
                    network=NetworkScope(
                        allowed_hosts=["localhost", "127.0.0.1"],
                        allow_outbound=False
                    )
                )

                self.identities.register_or_update_identity(
                    agent_id=agent_id,
                    name=agent_data.get("name", agent_id.title()),
                    application_id=app_source,
                    permissions=perms,
                    metadata={"icon": agent_data.get("icon", "🤖")},
                )
                logger.info("Watchdog registered initial identity for agent: %s", agent_id)
            else:
                # Synchronize permissions with active agent manifest tools
                if set(existing.permissions.tools) != set(tools):
                    existing.permissions.tools = tools
                    self.identities.register_or_update_identity(
                        agent_id=agent_id,
                        name=agent_data.get("name", agent_id.title()),
                        application_id=app_source,
                        permissions=existing.permissions,
                        metadata=existing.metadata or {"icon": agent_data.get("icon", "🤖")},
                    )
                    logger.info("Watchdog synced tools for agent: %s (%s)", agent_id, tools)


watchdog_service = WatchdogService()
