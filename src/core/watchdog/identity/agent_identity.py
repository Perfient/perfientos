"""
Agent Identity Manager: Manages lifecycle, metadata, scoped identities, and risk scoring.
"""
from __future__ import annotations
import json
import logging
import sqlite3
import threading
import time
from typing import Any
from core.watchdog.config import WATCHDOG_DB_PATH
from core.watchdog.audit.audit_logger import audit_logger
from core.watchdog.schemas import (
    AgentIdentity,
    AgentLifecycleStatus,
    AgentPermissions,
    EventCategory,
    SecuritySeverity,
)

logger = logging.getLogger(__name__)


class AgentIdentityManager:
    """Manages first-class agent identities, lifecycle states, and permission profiles."""

    def __init__(self, db_path: str = WATCHDOG_DB_PATH):
        self.db_path = db_path
        self._lock = threading.Lock()
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._get_connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS agent_identities (
                    agent_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    application_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    owner_user TEXT NOT NULL,
                    version TEXT NOT NULL,
                    status TEXT NOT NULL,
                    risk_score INTEGER NOT NULL DEFAULT 0,
                    permissions_json TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
            """)

    def register_or_update_identity(
        self,
        agent_id: str,
        name: str,
        application_id: str = "core",
        tenant_id: str = "default",
        owner_user: str = "system",
        version: str = "1.0.0",
        permissions: AgentPermissions | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> AgentIdentity:
        with self._lock:
            existing = self.get_identity(agent_id)
            perms = permissions or (existing.permissions if existing else AgentPermissions())
            meta = metadata or (existing.metadata if existing else {})
            now = time.time()

            status = existing.status if existing else AgentLifecycleStatus.APPROVED
            identity = AgentIdentity(
                agent_id=agent_id,
                name=name,
                application_id=application_id,
                tenant_id=tenant_id,
                owner_user=owner_user,
                version=version,
                status=status,
                permissions=perms,
                created_at=existing.created_at if existing else now,
                updated_at=now,
                risk_score=self.calculate_risk_score(perms),
                metadata=meta,
            )

            with self._get_connection() as conn:
                conn.execute("""
                    INSERT OR REPLACE INTO agent_identities (
                        agent_id, name, application_id, tenant_id, owner_user, version,
                        status, risk_score, permissions_json, metadata_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    identity.agent_id, identity.name, identity.application_id, identity.tenant_id,
                    identity.owner_user, identity.version, identity.status.value, identity.risk_score,
                    identity.permissions.model_dump_json(), json.dumps(identity.metadata),
                    identity.created_at, identity.updated_at
                ))

            audit_logger.log(
                category=EventCategory.IDENTITY_ACCESS,
                action_attempted="Register or update agent identity",
                agent_id=agent_id,
                app_id=application_id,
                tenant_id=tenant_id,
                details={"status": status.value, "risk_score": identity.risk_score},
            )
            return identity

    def get_identity(self, agent_id: str) -> AgentIdentity | None:
        with self._get_connection() as conn:
            row = conn.execute("SELECT * FROM agent_identities WHERE agent_id = ?", (agent_id,)).fetchone()
            if not row:
                return None
            return AgentIdentity(
                agent_id=row["agent_id"],
                name=row["name"],
                application_id=row["application_id"],
                tenant_id=row["tenant_id"],
                owner_user=row["owner_user"],
                version=row["version"],
                status=AgentLifecycleStatus(row["status"]),
                risk_score=row["risk_score"],
                permissions=AgentPermissions.model_validate_json(row["permissions_json"]),
                metadata=json.loads(row["metadata_json"]),
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def list_identities(self, tenant_id: str | None = None) -> list[AgentIdentity]:
        query = "SELECT * FROM agent_identities"
        params = []
        if tenant_id:
            query += " WHERE tenant_id = ?"
            params.append(tenant_id)
        query += " ORDER BY agent_id ASC"

        with self._get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            results = []
            for row in rows:
                results.append(AgentIdentity(
                    agent_id=row["agent_id"],
                    name=row["name"],
                    application_id=row["application_id"],
                    tenant_id=row["tenant_id"],
                    owner_user=row["owner_user"],
                    version=row["version"],
                    status=AgentLifecycleStatus(row["status"]),
                    risk_score=row["risk_score"],
                    permissions=AgentPermissions.model_validate_json(row["permissions_json"]),
                    metadata=json.loads(row["metadata_json"]),
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                ))
            return results

    def set_status(self, agent_id: str, new_status: AgentLifecycleStatus, reason: str = "") -> bool:
        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.execute(
                    "UPDATE agent_identities SET status = ?, updated_at = ? WHERE agent_id = ?",
                    (new_status.value, time.time(), agent_id)
                )
                if cursor.rowcount == 0:
                    return False

            audit_logger.log(
                category=EventCategory.AGENT_LIFECYCLE,
                severity=SecuritySeverity.HIGH if new_status in {AgentLifecycleStatus.SUSPENDED, AgentLifecycleStatus.DISABLED} else SecuritySeverity.INFORMATIONAL,
                agent_id=agent_id,
                action_attempted=f"Change agent lifecycle status to {new_status.value}",
                details={"new_status": new_status.value, "reason": reason},
            )
            return True

    def calculate_risk_score(self, perms: AgentPermissions) -> int:
        """Deterministic risk score based on permission scope breadth."""
        score = 0
        if perms.execution.allow_shell:
            score += 40
        if perms.execution.allow_code_execution:
            score += 30
        if perms.network.allow_outbound:
            score += 15
        if len(perms.filesystem.write) > 0:
            score += 10
        if len(perms.tools) > 5:
            score += 5
        return min(100, score)


agent_identity_manager = AgentIdentityManager()
