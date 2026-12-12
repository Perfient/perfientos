"""
Pydantic data models for PerfientOS App Packages, manifests, permissions, and security reports.
"""
from __future__ import annotations
import re
from enum import Enum
from typing import Any
from pydantic import BaseModel, Field, field_validator


APP_ID_REGEX = re.compile(r"^[a-z0-9][a-z0-9-_]{1,63}$")


class HazardSeverity(str, Enum):
    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


class HazardCategory(str, Enum):
    CODE_INJECTION = "code_injection"
    HARDCODED_SECRET = "hardcoded_secret"
    PATH_TRAVERSAL = "path_traversal"
    UNAUTHORIZED_PERMISSION = "unauthorized_permission"
    SUSPICIOUS_IMPORT = "suspicious_import"
    NETWORK_VIOLATION = "network_violation"
    SUBPROCESS_EXECUTION = "subprocess_execution"


class SecurityHazard(BaseModel):
    severity: HazardSeverity
    category: HazardCategory
    file: str
    line: int | None = None
    description: str
    remediation: str | None = None


class SecurityStatus(str, Enum):
    VERIFIED = "verified"
    WARNING = "warning"
    BLOCKED = "blocked"


class TrustTier(str, Enum):
    STATIC_SANDBOX = "static_sandbox"
    ISOLATED_CONTAINER = "isolated_container"
    NATIVE_VERIFIED = "native_verified"


class AppArchetype(str, Enum):
    NATIVE_PERFIENT = "native_perfient"
    STATIC_HTML = "static_html"
    VITE_SPA = "vite_spa"
    NODE_FULLSTACK = "node_fullstack"
    PYTHON_WEB = "python_web"
    DOCKER_APP = "docker_app"


class SecurityScanReport(BaseModel):
    passed: bool
    status: SecurityStatus
    score: int = Field(ge=0, le=100)
    scanned_files_count: int = 0
    hazards: list[SecurityHazard] = Field(default_factory=list)
    verified_capabilities: list[str] = Field(default_factory=list)
    timestamp: float = 0.0


class AppEntrypoints(BaseModel):
    backend: str | None = None
    frontend: str | None = None
    widget: str | None = None
    compose: str | None = None


class AppManifest(BaseModel):
    id: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    version: str = Field(min_length=1, max_length=32, default="1.0.0")
    description: str = ""
    release_notes: str = ""
    author: str = "Unknown"
    category: str = "Business"
    runtime: str = "python:3.12"
    entrypoints: AppEntrypoints = Field(default_factory=AppEntrypoints)
    icon: str = "box"
    tags: list[str] = Field(default_factory=list)
    builtin: bool = False
    archetype: str = "native_perfient"
    trust_tier: str = "native_verified"
    auto_adapted: bool = False
    source_framework: str = ""

    @field_validator("id")
    @classmethod
    def validate_app_id(cls, v: str) -> str:
        if not APP_ID_REGEX.fullmatch(v):
            raise ValueError(f"App id '{v}' is invalid. Must be 2-64 lowercase alphanumeric, hyphens, or underscores.")
        return v


class StoragePermissions(BaseModel):
    read: list[str] = Field(default_factory=list)
    write: list[str] = Field(default_factory=list)


class ModelPermissions(BaseModel):
    chat: list[str] = Field(default_factory=list)
    embeddings: list[str] = Field(default_factory=list)


class NetworkPermissions(BaseModel):
    outbound: bool = False
    allowed_hosts: list[str] = Field(default_factory=list)


class AccessControlPolicy(BaseModel):
    require_auth: bool = True
    access_mode: str = "all_users"  # "all_users" | "admin_only" | "selected_users"
    allowed_users: list[str] = Field(default_factory=list)
    allowed_agents: list[str] = Field(default_factory=list)
    csp_connect_src: list[str] = Field(default_factory=list)
    csp_font_style_hosts: list[str] = Field(
        default_factory=lambda: ["https://fonts.googleapis.com", "https://fonts.gstatic.com"]
    )


class AppPermissions(BaseModel):
    storage: StoragePermissions = Field(default_factory=StoragePermissions)
    models: ModelPermissions = Field(default_factory=ModelPermissions)
    network: NetworkPermissions = Field(default_factory=NetworkPermissions)
    tools: list[str] = Field(default_factory=list)
    human_approval_required: list[str] = Field(default_factory=list)
    access: AccessControlPolicy = Field(default_factory=AccessControlPolicy)
    env_vars_detected: list[str] = Field(default_factory=list)
    ai_bridge_mode: str = "none"  # "none" | "local_only" | "cloud_sanitized"


class DetectedAppProfile(BaseModel):
    id: str
    name: str
    version: str = "1.0.0"
    description: str = ""
    archetype: str
    trust_tier: str
    source_framework: str = ""
    has_perfient_yaml: bool = False
    needs_build: bool = False
    frontend_output_dir: str = "."
    build_tool: str = ""
    detected_env_vars: list[str] = Field(default_factory=list)
    ai_sdk_imports: list[str] = Field(default_factory=list)
    inferred_permissions: AppPermissions = Field(default_factory=AppPermissions)
    notes: list[str] = Field(default_factory=list)
    compatible: bool = True
    compatibility_status: str = "compatible"
    incompatibility_reason: str = ""
    compatibility_issues: list[str] = Field(default_factory=list)


class AppPackageInfo(BaseModel):
    manifest: AppManifest
    permissions: AppPermissions
    enabled: bool = True
    installed_at: float = 0.0
    security_report: SecurityScanReport
    path: str
    agents_count: int = 0
    skills_count: int = 0
    workflows_count: int = 0
    connectors_count: int = 0
    agents: list[dict[str, Any]] = Field(default_factory=list)
    skills: list[dict[str, Any]] = Field(default_factory=list)
    workflows: list[dict[str, Any]] = Field(default_factory=list)
    connectors: list[dict[str, Any]] = Field(default_factory=list)
