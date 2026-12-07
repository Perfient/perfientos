"""
Pydantic data schemas and enums for Perfient Watchdog Security Subsystem.
"""
from __future__ import annotations
import time
import uuid
from enum import Enum
from typing import Any
from pydantic import BaseModel, Field


class SecuritySeverity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFORMATIONAL = "informational"


class EventCategory(str, Enum):
    AGENT_LIFECYCLE = "agent_lifecycle"
    APP_LIFECYCLE = "app_lifecycle"
    IDENTITY_ACCESS = "identity_access"
    PERMISSION_CHANGE = "permission_change"
    CREDENTIAL_ACCESS = "credential_access"
    TOOL_INVOCATION = "tool_invocation"
    DATA_ACCESS = "data_access"
    NETWORK_ACCESS = "network_access"
    POLICY_VIOLATION = "policy_violation"
    SUSPICIOUS_ACTIVITY = "suspicious_activity"
    VULNERABILITY_SCAN = "vulnerability_scan"
    EXECUTION_INTERVENTION = "execution_intervention"
    ADMIN_ACTION = "admin_action"


class AuditEvent(BaseModel):
    event_id: str = Field(default_factory=lambda: f"evt_{uuid.uuid4().hex[:12]}")
    timestamp: float = Field(default_factory=time.time)
    category: EventCategory
    severity: SecuritySeverity = SecuritySeverity.INFORMATIONAL
    tenant_id: str = "default"
    user_id: str | None = None
    app_id: str | None = None
    agent_id: str | None = None
    execution_id: str | None = None
    resource_or_tool: str | None = None
    action_attempted: str
    policy_decision: str = "allow"  # allow, deny, intervene, require_approval
    execution_outcome: str = "success"  # success, failed, blocked, cancelled
    source_component: str = "watchdog"
    correlation_id: str = Field(default_factory=lambda: f"corr_{uuid.uuid4().hex[:10]}")
    details: dict[str, Any] = Field(default_factory=dict)
    prev_event_hash: str = ""
    event_hash: str = ""


class FindingStatus(str, Enum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"
    ACCEPTED_RISK = "accepted_risk"
    SUPPRESSED = "suppressed"


class FindingCategory(str, Enum):
    CODE_INJECTION = "code_injection"
    HARDCODED_SECRET = "hardcoded_secret"
    PATH_TRAVERSAL = "path_traversal"
    UNAUTHORIZED_PERMISSION = "unauthorized_permission"
    SUSPICIOUS_IMPORT = "suspicious_import"
    NETWORK_VIOLATION = "network_violation"
    SUBPROCESS_EXECUTION = "subprocess_execution"
    DEPENDENCY_VULNERABILITY = "dependency_vulnerability"
    CONTAINER_MISCONFIG = "container_misconfig"
    PROMPT_INJECTION = "prompt_injection"
    EXCESSIVE_AGENCY = "excessive_agency"
    INSECURE_CONFIGURATION = "insecure_configuration"


class SecurityFinding(BaseModel):
    finding_id: str = Field(default_factory=lambda: f"find_{uuid.uuid4().hex[:12]}")
    scan_id: str
    scanner_name: str
    rule_id: str
    target_id: str  # app_id, agent_id, or package
    category: FindingCategory
    severity: SecuritySeverity
    confidence: str = "high"  # low, medium, high, verified
    title: str
    description: str
    file_location: str | None = None
    line_number: int | None = None
    evidence_snippet: str | None = None
    potential_impact: str | None = None
    recommended_remediation: str | None = None
    status: FindingStatus = FindingStatus.OPEN
    detected_at: float = Field(default_factory=time.time)
    resolved_at: float | None = None
    resolution_notes: str | None = None


class AgentLifecycleStatus(str, Enum):
    REGISTERED = "registered"
    VALIDATING = "validating"
    APPROVED = "approved"
    IDLE = "idle"
    RUNNING = "running"
    SUSPENDED = "suspended"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    DISABLED = "disabled"


class FilesystemScope(BaseModel):
    read: list[str] = Field(default_factory=list)
    write: list[str] = Field(default_factory=list)


class NetworkScope(BaseModel):
    allowed_hosts: list[str] = Field(default_factory=list)
    allow_outbound: bool = False


class ExecutionLimits(BaseModel):
    allow_shell: bool = False
    allow_code_execution: bool = False
    max_duration_seconds: int = 300
    max_tool_invocations: int = 50
    max_retries: int = 3


class AgentPermissions(BaseModel):
    filesystem: FilesystemScope = Field(default_factory=FilesystemScope)
    network: NetworkScope = Field(default_factory=NetworkScope)
    tools: list[str] = Field(default_factory=list)
    connectors: list[str] = Field(default_factory=list)
    models: list[str] = Field(default_factory=list)
    execution: ExecutionLimits = Field(default_factory=ExecutionLimits)
    credentials_allowed: list[str] = Field(default_factory=list)


class AgentIdentity(BaseModel):
    agent_id: str
    name: str
    application_id: str = "core"
    tenant_id: str = "default"
    owner_user: str = "system"
    version: str = "1.0.0"
    status: AgentLifecycleStatus = AgentLifecycleStatus.APPROVED
    permissions: AgentPermissions = Field(default_factory=AgentPermissions)
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    risk_score: int = Field(default=0, ge=0, le=100)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ActiveExecution(BaseModel):
    execution_id: str = Field(default_factory=lambda: f"exec_{uuid.uuid4().hex[:12]}")
    agent_id: str
    application_id: str = "core"
    user_id: str | None = None
    started_at: float = Field(default_factory=time.time)
    status: AgentLifecycleStatus = AgentLifecycleStatus.RUNNING
    tool_invocations_count: int = 0
    recent_tools: list[dict[str, Any]] = Field(default_factory=list)
    cancellation_requested: bool = False
    cancellation_reason: str | None = None
    interventions: list[dict[str, Any]] = Field(default_factory=list)


class PolicyDecision(BaseModel):
    allowed: bool
    reason: str
    action: str = "allow"  # allow, deny, suspend, cancel, require_approval
    violation_category: str | None = None
    severity: SecuritySeverity = SecuritySeverity.LOW
