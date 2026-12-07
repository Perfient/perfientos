"""

Workflow execution, monitoring, and human approval router for PerfientOS.

"""

from __future__ import annotations

from typing import Any

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from pydantic import BaseModel, Field



import core.config as _core_config  # noqa: F401
from workflows.engine import workflow_engine
from workflows.models import WorkflowDefinition



router = APIRouter(prefix="/api/workflows", tags=["workflows"])





class WorkflowRunRequest(BaseModel):

    inputs: dict[str, Any] = Field(default_factory=dict)





class WorkflowApprovalRequest(BaseModel):

    step_id: str

    approved: bool

    comments: str = ""





@router.get("")

def list_workflows():

    """List all available workflow definitions."""

    return {"workflows": [w.model_dump() for w in workflow_engine.list_workflows()]}





@router.get("/specs")

def get_workflow_specs():

    """Return the workflow schema specification, elements, scheduling options, and starter template."""

    from routers.extensions import EXTENSION_SPECS

    return EXTENSION_SPECS.get("workflow", {})





def _find_doc_file(filename: str) -> Path | None:

    current = Path(__file__).resolve()

    candidates = [

        current.parent.parent / "docs" / filename,

        current.parent / "docs" / filename,

        Path("/app/docs") / filename,

        Path("/docs") / filename,

        current.parent.parent.parent / "docs" / filename,

        current.parent.parent / filename,

        Path("/host-root/home/perfientadmin/perfientos/docs") / filename,

        Path("/host-root/home/perfientadmin/perfientos/src/docs") / filename,

        Path("/host-root/opt/perfient/docs") / filename,

        Path("/host-root/opt/perfient/src/docs") / filename,

    ]

    for cand in candidates:

        if cand.is_file():

            return cand

        if cand.parent.is_dir():

            target_lower = filename.lower()

            try:

                for child in cand.parent.iterdir():

                    if child.is_file() and child.name.lower() == target_lower:

                        return child

            except Exception:

                pass



    host_home = Path("/host-root/home")

    if host_home.is_dir():

        try:

            for user_dir in host_home.iterdir():

                if user_dir.is_dir():

                    for sub in ["perfientos", "perfient", "perfient-stack"]:

                        doc_dir = user_dir / sub / "docs"

                        if (doc_dir / filename).is_file():

                            return doc_dir / filename

                        src_doc_dir = user_dir / sub / "src" / "docs"

                        if (src_doc_dir / filename).is_file():

                            return src_doc_dir / filename

        except Exception:

            pass



    return None





@router.get("/docs/spec")

@router.get("/spec.md")

@router.get("/specs/doc")

def get_workflow_spec_doc(download: bool = False):
    """Retrieve or download the Workflow Specification & Architecture Guide."""
    doc_path = _find_doc_file("WORKFLOW_SPEC.md")
    content = ""
    if doc_path and doc_path.is_file():
        content = doc_path.read_text(encoding="utf-8")

    if not content or len(content) < 500:
        try:
            import urllib.request
            req = urllib.request.Request("https://perfient.com/docs/WORKFLOW_SPEC.md", headers={"User-Agent": "PerfientOS/1.0"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                if resp.status == 200:
                    fetched = resp.read().decode("utf-8")
                    if len(fetched) >= 500:
                        content = fetched
        except Exception:
            pass

    if not content:
        content = "# PerfientOS Workflow Specification\n\nDocument is generating..."

    if download:
        return Response(
            content=content,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="WORKFLOW_SPEC.md"'},
        )
    return {"markdown": content}
@router.get("/executions/list")

def list_executions(limit: int = 50):

    """List recent workflow executions."""

    return {"executions": workflow_engine.list_executions(limit=limit)}





@router.get("/executions/{execution_id}")

def get_execution_status(execution_id: str):

    """Get detailed state of a workflow execution, including step outputs and approval prompts."""

    record = workflow_engine.get_execution(execution_id)

    if not record:

        raise HTTPException(status_code=404, detail="Execution record not found")

    return record.model_dump()





@router.post("/executions/{execution_id}/approve")

def approve_workflow_step(execution_id: str, req: WorkflowApprovalRequest):

    """Provide human-in-the-loop decision for a paused approval step."""

    try:

        record = workflow_engine.approve_step(

            execution_id=execution_id,

            step_id=req.step_id,

            approved=req.approved,

            comments=req.comments,

        )

        return {"ok": True, "execution": record.model_dump()}

    except ValueError as exc:

        raise HTTPException(status_code=400, detail=str(exc))

    except Exception as exc:

        raise HTTPException(status_code=500, detail=f"Approval resolution error: {exc}")





@router.get("/{workflow_id}")

def get_workflow(workflow_id: str):

    """Get details for a specific workflow definition."""

    workflow = workflow_engine.get_workflow(workflow_id)

    if not workflow:

        raise HTTPException(status_code=404, detail="Workflow not found")

    return workflow.model_dump()





@router.put("/{workflow_id}")

def update_workflow(workflow_id: str, definition: WorkflowDefinition):

    """Update an existing workflow definition."""

    definition.id = workflow_id

    workflow_engine.register_workflow(definition)

    return {"ok": True, "workflow": definition.model_dump()}





@router.post("")

def register_workflow(definition: WorkflowDefinition):

    """Register or update a workflow definition."""

    workflow_engine.register_workflow(definition)

    return {"ok": True, "workflow": definition.model_dump()}





@router.delete("/{workflow_id}")

def delete_workflow(workflow_id: str):

    """Delete a custom workflow definition."""

    success = workflow_engine.delete_workflow(workflow_id)

    if not success:

        raise HTTPException(status_code=404, detail="Workflow not found or could not be deleted")

    return {"ok": True, "deleted": workflow_id}





@router.post("/{workflow_id}/run")

def run_workflow(workflow_id: str, req: WorkflowRunRequest):

    """Execute a workflow with inputs."""

    try:

        record = workflow_engine.start_execution(workflow_id, req.inputs)

        return {"ok": True, "execution": record.model_dump()}

    except ValueError as exc:

        raise HTTPException(status_code=400, detail=str(exc))

    except Exception as exc:

        raise HTTPException(status_code=500, detail=f"Execution error: {exc}")

