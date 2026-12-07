"""
Dashboard statistics, system health, and execution telemetry router for PerfientOS.
"""
from __future__ import annotations
import os
import time
from typing import Any
from fastapi import APIRouter

import server
from ai.router import model_router
from core.config import DATA_DIR, HOST_ROOT
from workflows.engine import workflow_engine
from workflows.models import ExecutionStatus

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/overview")
def get_dashboard_overview() -> dict[str, Any]:
    """Provide aggregated real-time metrics for the PerfientOS Dashboard."""
    # 1. Agents overview — only installed, non-app agents ready for chat
    try:
        from core.runtime_manager import enrich_agent_runtime_fields
        from routers.system import _snapshot_docker_containers

        agents_map = server.load_agents()
        snap = _snapshot_docker_containers()
        active_agents = []
        for a in agents_map.values():
            if a.get("source_app"):
                continue
            rt_fields = enrich_agent_runtime_fields(a, snap)
            if rt_fields.get("agent_category") != "installed":
                continue
            active_agents.append({
                "id": a.get("id"),
                "name": a.get("name"),
                "description": a.get("description"),
                "icon": server.resolve_agent_icon(a.get("icon"), default="🤖"),
                "skills_count": len(a.get("skills", [])),
                "status": rt_fields.get("service_status") or "ready",
            })
    except Exception:
        active_agents = []

    # 2. Workflows & Executions
    workflows = workflow_engine.list_workflows()
    recent_executions = workflow_engine.list_executions(limit=20)
    pending_approvals = [
        e for e in recent_executions if e.get("status") == ExecutionStatus.WAITING_APPROVAL.value
    ]

    # 3. System resources & health
    root_disk = server._get_disk_usage(HOST_ROOT)
    ram = server._get_memory_usage()

    # 4. AI Runtime Health
    lemonade_provider = model_router.get_provider("lemonade")
    local_ai_healthy = lemonade_provider.is_healthy() if lemonade_provider else True

    # 5. Recent system events (from workflow executions and chat activity)
    recent_events = []
    for ex in recent_executions[:5]:
        recent_events.append({
            "type": "workflow",
            "title": f"Workflow {ex.get('workflow_id')}",
            "status": ex.get("status"),
            "timestamp": ex.get("started_at"),
            "detail": f"Execution ID: {ex.get('execution_id')}",
        })

    return {
        "status": "operational",
        "platform": {
            "name": "PerfientOS",
            "version": "1.0.0",
            "tagline": "Private AI. Built for Business.",
        },
        "stats": {
            "agents_count": len(active_agents),
            "workflows_count": len(workflows),
            "pending_approvals_count": len(pending_approvals),
            "executions_count": len(recent_executions),
        },
        "resources": {
            "ram": ram,
            "disk": {
                "total_gb": root_disk.get("total_gb", 0),
                "used_gb": root_disk.get("used_gb", 0),
                "free_gb": root_disk.get("free_gb", 0),
                "used_pct": root_disk.get("used_pct", 0),
            },
        },
        "ai_runtime": {
            "provider": "Lemonade Local Inference",
            "model": server.CHAT_MODEL_NAME,
            "coder_model": server.QWEN_CODER_MODEL,
            "status": "online" if local_ai_healthy else "offline",
        },
        "agents": active_agents,
        "workflows": [
            {
                "id": w.id,
                "name": w.name,
                "category": w.category,
                "steps_count": len(w.steps),
            }
            for w in workflows
        ],
        "pending_approvals": pending_approvals,
        "recent_events": recent_events,
    }
