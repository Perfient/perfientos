"""
Security Audit Logger with automated secret redaction and structured event recording.
"""
from __future__ import annotations
import logging
import re
import uuid
from typing import Any
from core.watchdog.audit.event_store import event_store
from core.watchdog.schemas import AuditEvent, EventCategory, SecuritySeverity

logger = logging.getLogger(__name__)

# Sensitive keys to scrub recursively from event detail dictionaries
SENSITIVE_KEYS = {
    "password", "secret", "token", "api_key", "apikey", "auth",
    "access_token", "private_key", "credentials", "tfa_secret", "totp"
}

# Regex to redact potential raw secrets in arbitrary string fields
REDACT_PATTERNS = [
    (re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----[\s\S]+?-----END (?:[A-Z]+ )?PRIVATE KEY-----"), "[REDACTED PRIVATE KEY]"),
    (re.compile(r"sk-[A-Za-z0-9_-]{20,}"), "[REDACTED OPENAI KEY]"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "[REDACTED AWS KEY]"),
    (re.compile(r"ghp_[a-zA-Z0-9]{36}"), "[REDACTED GITHUB TOKEN]"),
    (re.compile(r"Bearer\s+[A-Za-z0-9_\-\.]{15,}", re.IGNORECASE), "Bearer [REDACTED TOKEN]"),
]


def redact_secrets(val: Any) -> Any:
    """Recursively scrub secrets from strings, dictionaries, and lists."""
    if isinstance(val, str):
        redacted = val
        for pat, replacement in REDACT_PATTERNS:
            redacted = pat.sub(replacement, redacted)
        return redacted
    elif isinstance(val, dict):
        cleaned = {}
        for k, v in val.items():
            if any(s in str(k).lower() for s in SENSITIVE_KEYS):
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = redact_secrets(v)
        return cleaned
    elif isinstance(val, (list, tuple, set)):
        return [redact_secrets(item) for item in val]
    return val


class SecurityAuditLogger:
    """High-level security logger for Perfient Watchdog."""

    def __init__(self, store=event_store):
        self.store = store

    def log(
        self,
        category: EventCategory,
        action_attempted: str,
        severity: SecuritySeverity = SecuritySeverity.INFORMATIONAL,
        tenant_id: str = "default",
        user_id: str | None = None,
        app_id: str | None = None,
        agent_id: str | None = None,
        execution_id: str | None = None,
        resource_or_tool: str | None = None,
        policy_decision: str = "allow",
        execution_outcome: str = "success",
        source_component: str = "watchdog",
        correlation_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> AuditEvent:
        safe_details = redact_secrets(details or {})
        corr_id = correlation_id or f"corr_{uuid.uuid4().hex[:10]}"
        event = AuditEvent(
            category=category,
            severity=severity,
            tenant_id=tenant_id,
            user_id=user_id,
            app_id=app_id,
            agent_id=agent_id,
            execution_id=execution_id,
            resource_or_tool=resource_or_tool,
            action_attempted=action_attempted,
            policy_decision=policy_decision,
            execution_outcome=execution_outcome,
            source_component=source_component,
            correlation_id=corr_id,
            details=safe_details,
        )
        saved = self.store.record_event(event)
        if severity in {SecuritySeverity.HIGH, SecuritySeverity.CRITICAL}:
            logger.warning("WATCHDOG SECURITY ALERT [%s] %s: %s (agent=%s)", severity.value.upper(), action_attempted, policy_decision, agent_id)
        return saved

    def log_policy_violation(
        self,
        agent_id: str,
        resource_or_tool: str,
        reason: str,
        app_id: str | None = None,
        execution_id: str | None = None,
        severity: SecuritySeverity = SecuritySeverity.HIGH,
        details: dict[str, Any] | None = None,
    ) -> AuditEvent:
        return self.log(
            category=EventCategory.POLICY_VIOLATION,
            severity=severity,
            agent_id=agent_id,
            app_id=app_id,
            execution_id=execution_id,
            resource_or_tool=resource_or_tool,
            action_attempted=f"Invoke unauthorized resource/tool: {resource_or_tool}",
            policy_decision="deny",
            execution_outcome="blocked",
            details={"violation_reason": reason, **(details or {})},
        )

    def log_intervention(
        self,
        execution_id: str,
        agent_id: str,
        intervention_type: str,
        reason: str,
        user_id: str | None = None,
    ) -> AuditEvent:
        return self.log(
            category=EventCategory.EXECUTION_INTERVENTION,
            severity=SecuritySeverity.CRITICAL,
            user_id=user_id,
            agent_id=agent_id,
            execution_id=execution_id,
            action_attempted=f"Intervention: {intervention_type}",
            policy_decision="intervene",
            execution_outcome=intervention_type.lower(),
            details={"intervention_type": intervention_type, "reason": reason},
        )


audit_logger = SecurityAuditLogger()
