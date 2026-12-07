"""
Tamper-evident SQLite event store for Watchdog security audit events.
"""
from __future__ import annotations
import json
import logging
import os
import sqlite3
import threading
from typing import Any
from core.watchdog.config import WATCHDOG_DB_PATH
from core.watchdog.audit.integrity import GENESIS_HASH, compute_event_hash, verify_chain
from core.watchdog.schemas import AuditEvent, EventCategory, SecuritySeverity

logger = logging.getLogger(__name__)


class EventStore:
    """Thread-safe SQLite-backed audit event store with hash-chaining."""

    def __init__(self, db_path: str = WATCHDOG_DB_PATH):
        self.db_path = db_path
        self._lock = threading.Lock()
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._get_connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS audit_events (
                    seq_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT UNIQUE NOT NULL,
                    timestamp REAL NOT NULL,
                    category TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    user_id TEXT,
                    app_id TEXT,
                    agent_id TEXT,
                    execution_id TEXT,
                    resource_or_tool TEXT,
                    action_attempted TEXT NOT NULL,
                    policy_decision TEXT NOT NULL,
                    execution_outcome TEXT NOT NULL,
                    source_component TEXT NOT NULL,
                    correlation_id TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    prev_event_hash TEXT NOT NULL,
                    event_hash TEXT NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_events (timestamp DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_cat ON audit_events (category)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_agent ON audit_events (agent_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_app ON audit_events (app_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_exec ON audit_events (execution_id)")

    def get_latest_hash(self) -> str:
        with self._get_connection() as conn:
            row = conn.execute("SELECT event_hash FROM audit_events ORDER BY seq_id DESC LIMIT 1").fetchone()
            if row and row["event_hash"]:
                return row["event_hash"]
        return GENESIS_HASH

    def record_event(self, event: AuditEvent) -> AuditEvent:
        with self._lock:
            prev_hash = self.get_latest_hash()
            event.prev_event_hash = prev_hash
            raw_dict = event.model_dump()
            event.event_hash = compute_event_hash(raw_dict, prev_hash)

            with self._get_connection() as conn:
                conn.execute("""
                    INSERT INTO audit_events (
                        event_id, timestamp, category, severity, tenant_id, user_id,
                        app_id, agent_id, execution_id, resource_or_tool, action_attempted,
                        policy_decision, execution_outcome, source_component, correlation_id,
                        details_json, prev_event_hash, event_hash
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    event.event_id, event.timestamp, event.category.value if isinstance(event.category, EventCategory) else str(event.category),
                    event.severity.value if isinstance(event.severity, SecuritySeverity) else str(event.severity),
                    event.tenant_id, event.user_id, event.app_id, event.agent_id, event.execution_id,
                    event.resource_or_tool, event.action_attempted, event.policy_decision,
                    event.execution_outcome, event.source_component, event.correlation_id,
                    json.dumps(event.details), event.prev_event_hash, event.event_hash
                ))
            return event

    def list_events(
        self,
        tenant_id: str | None = None,
        category: str | None = None,
        severity: str | None = None,
        agent_id: str | None = None,
        app_id: str | None = None,
        execution_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses = []
        params = []

        if tenant_id:
            clauses.append("tenant_id = ?")
            params.append(tenant_id)
        if category:
            clauses.append("category = ?")
            params.append(category)
        if severity:
            clauses.append("severity = ?")
            params.append(severity)
        if agent_id:
            clauses.append("agent_id = ?")
            params.append(agent_id)
        if app_id:
            clauses.append("app_id = ?")
            params.append(app_id)
        if execution_id:
            clauses.append("execution_id = ?")
            params.append(execution_id)

        where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        query = f"""
            SELECT * FROM audit_events
            {where_clause}
            ORDER BY seq_id DESC
            LIMIT ? OFFSET ?
        """
        params.extend([limit, offset])

        with self._get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            results = []
            for r in rows:
                item = dict(r)
                try:
                    item["details"] = json.loads(item.pop("details_json", "{}"))
                except Exception:
                    item["details"] = {}
                results.append(item)
            return results

    def count_events(self, category: str | None = None, severity: str | None = None) -> int:
        clauses = []
        params = []
        if category:
            clauses.append("category = ?")
            params.append(category)
        if severity:
            clauses.append("severity = ?")
            params.append(severity)
        where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        query = f"SELECT COUNT(*) FROM audit_events {where_clause}"

        with self._get_connection() as conn:
            row = conn.execute(query, params).fetchone()
            return row[0] if row else 0

    def verify_integrity(self) -> tuple[bool, str | None, int]:
        with self._get_connection() as conn:
            rows = conn.execute("SELECT * FROM audit_events ORDER BY seq_id ASC").fetchall()
            events = []
            for r in rows:
                item = dict(r)
                try:
                    item["details"] = json.loads(item.pop("details_json", "{}"))
                except Exception:
                    item["details"] = {}
                item.pop("seq_id", None)
                events.append(item)

        valid, reason = verify_chain(events)
        return valid, reason, len(events)


event_store = EventStore()
