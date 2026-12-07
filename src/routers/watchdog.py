"""
FastAPI Router for Perfient Watchdog Security & Governance Subsystem.
"""
from __future__ import annotations
import logging
from pathlib import Path
from typing import Any
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from core.watchdog.service import watchdog_service
from core.watchdog.schemas import (
    AgentLifecycleStatus,
    FindingStatus,
    SecuritySeverity,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/watchdog", tags=["watchdog"])


class StatusUpdateRequest(BaseModel):
    status: str
    reason: str = ""


class PermissionChangeRequest(BaseModel):
    field_name: str
    value: str


class FindingStatusRequest(BaseModel):
    status: str
    notes: str = ""


class EmergencyStopRequest(BaseModel):
    reason: str = "Admin emergency kill switch triggered"


class ScanRequest(BaseModel):
    target_id: str
    package_path: str | None = None


class RunFrameworkRequest(BaseModel):
    target_id: str
    options: dict[str, Any] | None = None


class StoreCredentialRequest(BaseModel):
    secret_id: str
    name: str
    secret_value: str
    tenant_id: str = "default"
    allowed_agents: list[str] = []


@router.get("/overview")
def get_security_overview():
    """Returns platform security posture, score, metrics, and recent events."""
    posture = watchdog_service.risk.calculate_posture()
    active_execs = watchdog_service.exec_mon.list_active_executions()
    recent_events = watchdog_service.events.list_events(limit=8)
    frameworks = watchdog_service.frameworks.list_frameworks()

    return {
        "status": "operational",
        "subsystem": "Perfient Watchdog",
        "posture": posture,
        "active_executions_count": len([e for e in active_execs if e.status == AgentLifecycleStatus.RUNNING]),
        "total_registered_agents": len(watchdog_service.identities.list_identities()),
        "enabled_frameworks_count": len([f for f in frameworks if f.status.value == "enabled"]),
        "recent_audit_events": recent_events,
    }


@router.get("/agents")
def list_agents():
    """List all agents with governance metadata, risk score, and permission summary."""
    return watchdog_service.agent_mon.get_agent_overview()


@router.get("/agents/{agent_id}")
def get_agent(agent_id: str):
    """Retrieve detailed identity and active execution state of an agent."""
    detail = watchdog_service.agent_mon.get_agent_detail(agent_id)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Agent '{agent_id}' not found.")
    return detail


@router.post("/agents/{agent_id}/status")
def update_agent_status(agent_id: str, req: StatusUpdateRequest):
    """Update agent lifecycle status (e.g. approve, suspend, disable)."""
    try:
        new_status = AgentLifecycleStatus(req.status.lower())
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid status '{req.status}'.")

    ok = watchdog_service.identities.set_status(agent_id, new_status, reason=req.reason)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Agent '{agent_id}' not found.")
    return {"ok": True, "agent_id": agent_id, "status": new_status.value}


@router.post("/agents/{agent_id}/permissions/grant")
def grant_agent_permission(agent_id: str, req: PermissionChangeRequest):
    """Grant action-level permission to an agent."""
    ok = watchdog_service.permissions.grant_permission(agent_id, req.field_name, req.value)
    if not ok:
        raise HTTPException(status_code=400, detail="Could not grant permission. Check parameters.")
    return {"ok": True, "agent_id": agent_id, "granted": {req.field_name: req.value}}


@router.post("/agents/{agent_id}/permissions/revoke")
def revoke_agent_permission(agent_id: str, req: PermissionChangeRequest):
    """Revoke action-level permission from an agent."""
    ok = watchdog_service.permissions.revoke_permission(agent_id, req.field_name, req.value)
    if not ok:
        raise HTTPException(status_code=400, detail="Could not revoke permission. Check parameters.")
    return {"ok": True, "agent_id": agent_id, "revoked": {req.field_name: req.value}}


@router.get("/executions")
def list_executions(agent_id: str | None = None):
    """List active and recent executions with live status and tool invocation telemetry."""
    execs = watchdog_service.exec_mon.list_active_executions(agent_id=agent_id)
    return [e.model_dump() for e in execs]


@router.post("/executions/{execution_id}/cancel")
def cancel_execution(execution_id: str, req: StatusUpdateRequest):
    """Cancel a running agent execution safely and idempotently."""
    ok = watchdog_service.cancellation.cancel_execution(execution_id, reason=req.reason or "Cancelled by user")
    if not ok:
        raise HTTPException(status_code=404, detail=f"Execution '{execution_id}' not found.")
    return {"ok": True, "execution_id": execution_id, "status": "cancelled"}


@router.post("/emergency-stop")
def emergency_stop(req: EmergencyStopRequest):
    """Engage global emergency kill switch: cancel all running executions and suspend agents."""
    result = watchdog_service.cancellation.emergency_stop_all(reason=req.reason)
    return result


@router.get("/findings")
def list_findings(
    target_id: str | None = None,
    status: str | None = None,
    severity: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
):
    """Query security findings with optional filters for target, status, and severity."""
    st = FindingStatus(status.lower()) if status else None
    sev = SecuritySeverity(severity.lower()) if severity else None
    findings = watchdog_service.vulnerabilities.list_findings(
        target_id=target_id,
        status=st,
        severity=sev,
        limit=limit,
    )
    return [f.model_dump() for f in findings]


@router.post("/findings/{finding_id}/status")
def update_finding_status(finding_id: str, req: FindingStatusRequest):
    """Update status of a security finding (acknowledged, resolved, accepted_risk, suppressed)."""
    try:
        new_status = FindingStatus(req.status.lower())
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid finding status '{req.status}'.")

    ok = watchdog_service.vulnerabilities.update_finding_status(
        finding_id=finding_id,
        new_status=new_status,
        notes=req.notes,
    )
    if not ok:
        raise HTTPException(status_code=404, detail=f"Finding '{finding_id}' not found.")
    return {"ok": True, "finding_id": finding_id, "status": new_status.value}


@router.get("/logs")
def list_audit_logs(
    category: str | None = None,
    severity: str | None = None,
    agent_id: str | None = None,
    app_id: str | None = None,
    execution_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    """Search and filter the structured security audit trail."""
    events = watchdog_service.events.list_events(
        category=category,
        severity=severity,
        agent_id=agent_id,
        app_id=app_id,
        execution_id=execution_id,
        limit=limit,
        offset=offset,
    )
    total_count = watchdog_service.events.count_events(category=category, severity=severity)
    return {
        "total": total_count,
        "limit": limit,
        "offset": offset,
        "events": events,
    }


@router.get("/logs/verify")
def verify_audit_log_chain():
    """Verify cryptographic hash-chaining integrity of the audit log."""
    valid, reason, count = watchdog_service.events.verify_integrity()
    return {
        "valid": valid,
        "verified_events_count": count,
        "reason": reason,
        "tamper_evident": True,
    }


@router.post("/scans/run")
def run_scan(req: ScanRequest):
    """Execute on-demand security scan for an application package or agent."""
    path = Path(req.package_path) if req.package_path else None
    if not path or not path.is_dir():
        # Fallback to standard apps dir
        from core.apps.manager import app_manager
        path = app_manager.apps_dir / req.target_id

    if not path.is_dir():
        raise HTTPException(status_code=404, detail=f"Target directory for '{req.target_id}' not found.")

    findings = watchdog_service.vulnerabilities.scan_app_directory(target_id=req.target_id, app_dir=path)
    # Check for requirements.txt in app
    req_file = path / "requirements.txt"
    if req_file.is_file():
        dep_findings = watchdog_service.dependencies.scan_file(req.target_id, req_file)
        findings.extend(dep_findings)

    return {
        "target_id": req.target_id,
        "findings_count": len(findings),
        "findings": [f.model_dump() for f in findings],
    }


@router.get("/frameworks")
def list_frameworks():
    """List approved external security frameworks, capabilities, and statuses."""
    items = watchdog_service.frameworks.list_frameworks()
    return [i.model_dump() for i in items]


@router.post("/frameworks/{framework_id}/status")
def set_framework_status(framework_id: str, req: StatusUpdateRequest):
    """Enable or disable an external security framework."""
    from core.watchdog.integrations.base import FrameworkStatus
    try:
        new_status = FrameworkStatus(req.status.lower())
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid framework status '{req.status}'.")

    ok = watchdog_service.frameworks.set_status(framework_id, new_status)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Framework '{framework_id}' not found.")
    return {"ok": True, "framework_id": framework_id, "status": new_status.value}


@router.post("/frameworks/{framework_id}/run")
def run_framework_scan(framework_id: str, req: RunFrameworkRequest):
    """Execute external framework evaluation in an isolated environment."""
    try:
        findings = watchdog_service.frameworks.run_framework(
            framework_id=framework_id,
            target_id=req.target_id,
            options=req.options,
        )
        return {
            "framework_id": framework_id,
            "target_id": req.target_id,
            "findings_count": len(findings),
            "findings": [f.model_dump() for f in findings],
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/credentials")
def list_credentials(tenant_id: str = "default"):
    """List securely registered credential descriptors (secrets are never returned)."""
    return watchdog_service.credentials.list_credentials(tenant_id=tenant_id)


@router.post("/credentials")
def store_credential(req: StoreCredentialRequest):
    """Store credential encrypted at rest with scoped agent access."""
    ok = watchdog_service.credentials.store_credential(
        secret_id=req.secret_id,
        name=req.name,
        secret_value=req.secret_value,
        tenant_id=req.tenant_id,
        allowed_agents=req.allowed_agents,
    )
    return {"ok": ok, "secret_id": req.secret_id}
