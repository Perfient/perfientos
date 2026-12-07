"""
Permission Manager: Runtime least-privilege action verification and authorization.
"""
from __future__ import annotations
import logging
import os
from pathlib import Path
from core.watchdog.audit.audit_logger import audit_logger
from core.watchdog.identity.agent_identity import agent_identity_manager
from core.watchdog.schemas import (
    AgentLifecycleStatus,
    EventCategory,
    PolicyDecision,
    SecuritySeverity,
)

logger = logging.getLogger(__name__)


class PermissionManager:
    """Evaluates and enforces granular scoped permissions for agent identities."""

    def __init__(self, identity_mgr=agent_identity_manager):
        self.identity_mgr = identity_mgr

    def check_tool_access(self, agent_id: str, tool_name: str, execution_id: str | None = None) -> PolicyDecision:
        identity = self.identity_mgr.get_identity(agent_id)
        if not identity:
            # Deny by default if identity unknown
            audit_logger.log_policy_violation(
                agent_id=agent_id,
                resource_or_tool=tool_name,
                reason=f"Agent '{agent_id}' does not have a registered identity",
                execution_id=execution_id,
            )
            return PolicyDecision(
                allowed=False,
                reason=f"Unknown agent identity: '{agent_id}'",
                action="deny",
                violation_category="unauthorized_identity",
                severity=SecuritySeverity.HIGH,
            )

        if identity.status in {AgentLifecycleStatus.SUSPENDED, AgentLifecycleStatus.DISABLED}:
            audit_logger.log_policy_violation(
                agent_id=agent_id,
                resource_or_tool=tool_name,
                reason=f"Agent is in {identity.status.value} state",
                execution_id=execution_id,
            )
            return PolicyDecision(
                allowed=False,
                reason=f"Agent '{agent_id}' is {identity.status.value}",
                action="deny",
                violation_category="agent_suspended",
                severity=SecuritySeverity.HIGH,
            )

        # Check explicit tool allowlist
        allowed_tools = identity.permissions.tools
        if "*" not in allowed_tools and tool_name not in allowed_tools:
            audit_logger.log_policy_violation(
                agent_id=agent_id,
                resource_or_tool=tool_name,
                reason=f"Tool '{tool_name}' not in agent's allowed tools list {allowed_tools}",
                execution_id=execution_id,
            )
            return PolicyDecision(
                allowed=False,
                reason=f"Tool '{tool_name}' not permitted for agent '{agent_id}'",
                action="deny",
                violation_category="unauthorized_tool",
                severity=SecuritySeverity.HIGH,
            )

        return PolicyDecision(allowed=True, reason="Tool access permitted by policy", action="allow")

    def check_filesystem_access(
        self, agent_id: str, target_path: str, mode: str = "read", execution_id: str | None = None
    ) -> PolicyDecision:
        identity = self.identity_mgr.get_identity(agent_id)
        if not identity:
            return PolicyDecision(allowed=False, reason="Unknown agent identity", action="deny")

        if identity.status in {AgentLifecycleStatus.SUSPENDED, AgentLifecycleStatus.DISABLED}:
            return PolicyDecision(allowed=False, reason=f"Agent is {identity.status.value}", action="deny")

        raw_parts = str(target_path).replace("\\", "/").split("/")
        # Block traversal patterns immediately
        if ".." in raw_parts:
            audit_logger.log_policy_violation(
                agent_id=agent_id,
                resource_or_tool=str(target_path),
                reason="Path traversal attempt detected",
                execution_id=execution_id,
                severity=SecuritySeverity.CRITICAL,
            )
            return PolicyDecision(
                allowed=False,
                reason="Path traversal sequence forbidden",
                action="deny",
                violation_category="path_traversal",
                severity=SecuritySeverity.CRITICAL,
            )

        clean_path = os.path.normpath(str(target_path)).replace("\\", "/")

        scope = identity.permissions.filesystem
        allowed_dirs = scope.write if mode == "write" else scope.read

        # If empty allowlist, deny by default unless general core workspace
        if not allowed_dirs:
            # Check default fallback
            audit_logger.log_policy_violation(
                agent_id=agent_id,
                resource_or_tool=clean_path,
                reason=f"No permitted filesystem {mode} paths defined for agent",
                execution_id=execution_id,
            )
            return PolicyDecision(
                allowed=False,
                reason=f"Filesystem {mode} access denied: no paths in scope",
                action="deny",
                violation_category="unauthorized_filesystem",
            )

        matched = any(clean_path.startswith(os.path.normpath(d).replace("\\", "/")) or d == "*" for d in allowed_dirs)
        if not matched:
            audit_logger.log_policy_violation(
                agent_id=agent_id,
                resource_or_tool=clean_path,
                reason=f"Path not within permitted {mode} directories: {allowed_dirs}",
                execution_id=execution_id,
            )
            return PolicyDecision(
                allowed=False,
                reason=f"Path '{clean_path}' outside permitted {mode} scope",
                action="deny",
                violation_category="unauthorized_filesystem",
            )

        return PolicyDecision(allowed=True, reason=f"Filesystem {mode} permitted", action="allow")

    def check_network_access(self, agent_id: str, host: str, execution_id: str | None = None) -> PolicyDecision:
        identity = self.identity_mgr.get_identity(agent_id)
        if not identity:
            return PolicyDecision(allowed=False, reason="Unknown agent identity", action="deny")

        net_scope = identity.permissions.network
        if not net_scope.allow_outbound and not net_scope.allowed_hosts:
            audit_logger.log_policy_violation(
                agent_id=agent_id,
                resource_or_tool=host,
                reason="Outbound network access disabled for this agent",
                execution_id=execution_id,
            )
            return PolicyDecision(
                allowed=False,
                reason="Network outbound access disabled",
                action="deny",
                violation_category="network_violation",
            )

        clean_host = host.lower().strip()
        if "*" in net_scope.allowed_hosts or clean_host in [h.lower() for h in net_scope.allowed_hosts]:
            return PolicyDecision(allowed=True, reason="Network host permitted", action="allow")

        audit_logger.log_policy_violation(
            agent_id=agent_id,
            resource_or_tool=host,
            reason=f"Host '{host}' not in allowed hosts {net_scope.allowed_hosts}",
            execution_id=execution_id,
        )
        return PolicyDecision(
            allowed=False,
            reason=f"Host '{host}' not permitted by network policy",
            action="deny",
            violation_category="network_violation",
        )

    def grant_permission(self, agent_id: str, field_name: str, value: str, admin_user: str = "admin") -> bool:
        identity = self.identity_mgr.get_identity(agent_id)
        if not identity:
            return False

        perms = identity.permissions
        if field_name == "tool" and value not in perms.tools:
            perms.tools.append(value)
        elif field_name == "connector" and value not in perms.connectors:
            perms.connectors.append(value)
        elif field_name == "model" and value not in perms.models:
            perms.models.append(value)
        elif field_name == "fs_read" and value not in perms.filesystem.read:
            perms.filesystem.read.append(value)
        elif field_name == "fs_write" and value not in perms.filesystem.write:
            perms.filesystem.write.append(value)
        elif field_name == "net_host" and value not in perms.network.allowed_hosts:
            perms.network.allowed_hosts.append(value)
        else:
            return False

        self.identity_mgr.register_or_update_identity(
            agent_id=identity.agent_id,
            name=identity.name,
            application_id=identity.application_id,
            tenant_id=identity.tenant_id,
            permissions=perms,
        )

        audit_logger.log(
            category=EventCategory.PERMISSION_CHANGE,
            user_id=admin_user,
            agent_id=agent_id,
            action_attempted=f"Grant {field_name}: {value}",
            policy_decision="grant",
            details={"field": field_name, "value": value},
        )
        return True

    def revoke_permission(self, agent_id: str, field_name: str, value: str, admin_user: str = "admin") -> bool:
        identity = self.identity_mgr.get_identity(agent_id)
        if not identity:
            return False

        perms = identity.permissions
        if field_name == "tool" and value in perms.tools:
            perms.tools.remove(value)
        elif field_name == "connector" and value in perms.connectors:
            perms.connectors.remove(value)
        elif field_name == "model" and value in perms.models:
            perms.models.remove(value)
        elif field_name == "fs_read" and value in perms.filesystem.read:
            perms.filesystem.read.remove(value)
        elif field_name == "fs_write" and value in perms.filesystem.write:
            perms.filesystem.write.remove(value)
        elif field_name == "net_host" and value in perms.network.allowed_hosts:
            perms.network.allowed_hosts.remove(value)
        else:
            return False

        self.identity_mgr.register_or_update_identity(
            agent_id=identity.agent_id,
            name=identity.name,
            application_id=identity.application_id,
            tenant_id=identity.tenant_id,
            permissions=perms,
        )

        audit_logger.log(
            category=EventCategory.PERMISSION_CHANGE,
            user_id=admin_user,
            agent_id=agent_id,
            action_attempted=f"Revoke {field_name}: {value}",
            policy_decision="revoke",
            details={"field": field_name, "value": value},
        )
        return True


permission_manager = PermissionManager()
