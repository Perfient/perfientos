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


class AppPermissions(BaseModel):
    storage: StoragePermissions = Field(default_factory=StoragePermissions)
    models: ModelPermissions = Field(default_factory=ModelPermissions)
    network: NetworkPermissions = Field(default_factory=NetworkPermissions)
    tools: list[str] = Field(default_factory=list)
    human_approval_required: list[str] = Field(default_factory=list)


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
