"""
Credential Manager & Isolation Broker: Scoped secrets and ephemeral credential leasing.
"""
from __future__ import annotations
import base64
import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from typing import Any
from core.watchdog.config import WATCHDOG_DB_PATH, WATCHDOG_HMAC_SECRET
from core.watchdog.audit.audit_logger import audit_logger
from core.watchdog.identity.agent_identity import agent_identity_manager
from core.watchdog.schemas import EventCategory, SecuritySeverity

logger = logging.getLogger(__name__)


def _xor_cipher(data: bytes, key: bytes) -> bytes:
    """Deterministic stream obfuscation/encryption using SHA-256 keystream."""
    out = bytearray(len(data))
    for i in range(len(data)):
        sub_key = hashlib.sha256(key + str(i // 32).encode("utf-8")).digest()
        out[i] = data[i] ^ sub_key[i % 32]
    return bytes(out)


class CredentialBroker:
    """Thread-safe credential manager providing encryption-at-rest and ephemeral leasing."""

    def __init__(self, db_path: str = WATCHDOG_DB_PATH, master_key: str = WATCHDOG_HMAC_SECRET, identity_mgr=None):
        self.db_path = db_path
        self.master_key = hashlib.sha256(master_key.encode("utf-8")).digest()
        self._identity_mgr = identity_mgr or agent_identity_manager
        self._lock = threading.Lock()
        self._active_leases: dict[str, dict[str, Any]] = {}
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._get_connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS encrypted_credentials (
                    secret_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    encrypted_value TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    allowed_agents_json TEXT NOT NULL
                )
            """)

    def _encrypt(self, plaintext: str) -> str:
        enc = _xor_cipher(plaintext.encode("utf-8"), self.master_key)
        return base64.b64encode(enc).decode("utf-8")

    def _decrypt(self, ciphertext: str) -> str:
        raw = base64.b64decode(ciphertext.encode("utf-8"))
        dec = _xor_cipher(raw, self.master_key)
        return dec.decode("utf-8")

    def store_credential(
        self,
        secret_id: str,
        name: str,
        secret_value: str,
        tenant_id: str = "default",
        allowed_agents: list[str] | None = None,
    ) -> bool:
        with self._lock:
            enc = self._encrypt(secret_value)
            agents = allowed_agents or []
            now = time.time()
            with self._get_connection() as conn:
                conn.execute("""
                    INSERT OR REPLACE INTO encrypted_credentials (
                        secret_id, tenant_id, name, encrypted_value, created_at, updated_at, allowed_agents_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (secret_id, tenant_id, name, enc, now, now, json.dumps(agents)))

            audit_logger.log(
                category=EventCategory.CREDENTIAL_ACCESS,
                action_attempted="Store encrypted credential",
                tenant_id=tenant_id,
                details={"secret_id": secret_id, "name": name, "allowed_agents": agents},
            )
            return True

    def lease_credential(
        self,
        secret_id: str,
        agent_id: str,
        execution_id: str | None = None,
        ttl_seconds: int = 120,
    ) -> tuple[str | None, str | None]:
        """
        Request ephemeral access to a credential. Returns (lease_token, decrypted_value)
        or (None, None) if unauthorized.
        """
        identity = self._identity_mgr.get_identity(agent_id)
        if not identity:
            audit_logger.log_policy_violation(
                agent_id=agent_id,
                resource_or_tool=secret_id,
                reason="Unregistered agent attempted to lease credential",
                execution_id=execution_id,
                severity=SecuritySeverity.CRITICAL,
            )
            return None, None

        with self._get_connection() as conn:
            row = conn.execute("SELECT * FROM encrypted_credentials WHERE secret_id = ?", (secret_id,)).fetchone()
            if not row:
                return None, None

            allowed_agents = json.loads(row["allowed_agents_json"])
            if "*" not in allowed_agents and agent_id not in allowed_agents:
                audit_logger.log_policy_violation(
                    agent_id=agent_id,
                    resource_or_tool=secret_id,
                    reason=f"Agent '{agent_id}' is not authorized to access secret '{secret_id}'",
                    execution_id=execution_id,
                    severity=SecuritySeverity.HIGH,
                )
                return None, None

            plaintext = self._decrypt(row["encrypted_value"])

        lease_token = f"lease_{uuid.uuid4().hex[:12]}"
        expires_at = time.time() + ttl_seconds
        with self._lock:
            self._active_leases[lease_token] = {
                "secret_id": secret_id,
                "agent_id": agent_id,
                "execution_id": execution_id,
                "expires_at": expires_at,
            }

        audit_logger.log(
            category=EventCategory.CREDENTIAL_ACCESS,
            agent_id=agent_id,
            execution_id=execution_id,
            resource_or_tool=secret_id,
            action_attempted="Issue ephemeral credential lease",
            policy_decision="lease_granted",
            details={"lease_token": lease_token, "ttl_seconds": ttl_seconds},
        )
        return lease_token, plaintext

    def revoke_lease(self, lease_token: str) -> bool:
        with self._lock:
            lease = self._active_leases.pop(lease_token, None)
            if lease:
                audit_logger.log(
                    category=EventCategory.CREDENTIAL_ACCESS,
                    agent_id=lease.get("agent_id"),
                    action_attempted="Revoke credential lease",
                    policy_decision="revoked",
                    details={"lease_token": lease_token},
                )
                return True
        return False

    def list_credentials(self, tenant_id: str = "default") -> list[dict[str, Any]]:
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT secret_id, tenant_id, name, created_at, updated_at, allowed_agents_json FROM encrypted_credentials WHERE tenant_id = ?",
                (tenant_id,)
            ).fetchall()
            return [
                {
                    "secret_id": r["secret_id"],
                    "tenant_id": r["tenant_id"],
                    "name": r["name"],
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                    "allowed_agents": json.loads(r["allowed_agents_json"]),
                }
                for r in rows
            ]


credential_broker = CredentialBroker()
