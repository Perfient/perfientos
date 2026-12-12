"""

Workflow execution, monitoring, and human approval router for PerfientOS.

"""

from __future__ import annotations

from typing import Any

from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse

from pydantic import BaseModel, Field



import core.config as _core_config  # noqa: F401
from workflows.engine import workflow_engine
from workflows.models import WorkflowDefinition



router = APIRouter(prefix="/api/workflows", tags=["workflows"])





class WorkflowRunRequest(BaseModel):

    inputs: dict[str, Any] = Field(default_factory=dict)
    async_run: bool = False





class WorkflowApprovalRequest(BaseModel):

    step_id: str

    approved: bool

    comments: str = ""





@router.get("")
@router.get("/", include_in_schema=False)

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





@router.get("/scheduler/status")
def get_workflow_scheduler_status():
    """Inspect active workflow cron scheduler state, timezone, and scheduled workflows."""
    return workflow_engine.get_scheduler_status()


@router.delete("/executions")
def clear_workflow_executions(workflow_id: str | None = None):
    """Delete executed workflow history records (optionally filtered by workflow_id)."""
    deleted_count = workflow_engine.clear_executions(workflow_id=workflow_id)
    return {"ok": True, "deleted_count": deleted_count}


@router.delete("/executions/{execution_id}")
def delete_workflow_execution(execution_id: str):
    """Delete a single executed workflow record."""
    if not workflow_engine.delete_execution(execution_id):
        raise HTTPException(status_code=404, detail="Execution record not found")
    return {"ok": True, "deleted": execution_id}


@router.get("/communication-hub/knowledge-base")
def get_communication_hub_knowledge_base(destination_path: str = "Documents/Communication_Hub_KB"):
    """Retrieve the latest Communication Hub digest, action items, reminders, and Knowledge Base snapshot."""
    from workflows.comm_hub_intelligence import read_knowledge_base_snapshot

    try:
        return read_knowledge_base_snapshot(destination_path=destination_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/import/inspect")
async def inspect_python_workflow_upload(
    file: UploadFile | None = File(None),
    raw_code: str | None = Form(None),
    path: str | None = Form(None),
):
    """Inspect a Python workflow script or zip bundle for vulnerabilities and dependencies."""
    from workflows.script_importer import inspect_python_workflow

    try:
        file_bytes = await file.read() if file is not None else None
        filename = file.filename if file is not None else None
        return inspect_python_workflow(
            filename=filename,
            file_bytes=file_bytes,
            raw_code=raw_code,
            box_path=path,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Inspection error: {exc}")


@router.post("/import/python")
async def import_python_workflow_upload(
    file: UploadFile | None = File(None),
    raw_code: str | None = Form(None),
    path: str | None = Form(None),
    workflow_id: str | None = Form(None),
    name: str | None = Form(None),
    description: str | None = Form(None),
    category: str | None = Form(None),
    trigger_type: str | None = Form("manual"),
    schedule: str | None = Form(""),
    event_trigger: str | None = Form(""),
    default_inputs: str | None = Form(None),
    output_destination_path: str | None = Form("/data/Documents/Workflow_Outcomes"),
    install_dependencies: bool = Form(False),
    force: bool = Form(False),
):
    """Scan, register, and optionally install dependencies for an imported Python workflow."""
    from workflows.script_importer import WorkflowSecurityBlockedError, parse_workflow_inputs_text, persist_python_workflow

    try:
        file_bytes = await file.read() if file is not None else None
        filename = file.filename if file is not None else None
        parsed_defaults = parse_workflow_inputs_text(default_inputs)
        return persist_python_workflow(
            filename=filename,
            file_bytes=file_bytes,
            raw_code=raw_code,
            box_path=path,
            workflow_id=workflow_id,
            name=name,
            description=description,
            category=category,
            trigger_type=trigger_type,
            schedule=schedule,
            event_trigger=event_trigger,
            default_inputs=parsed_defaults,
            output_destination_path=output_destination_path,
            install_dependencies=install_dependencies,
            force=force,
            engine=workflow_engine,
        )
    except WorkflowSecurityBlockedError as sec_exc:
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "detail": str(sec_exc),
                "hazards": sec_exc.report.get("hazards", []),
                "security_report": sec_exc.report,
            },
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Import error: {exc}")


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
@router.post("/", include_in_schema=False)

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
@router.post("/{workflow_id}/execute")
def run_workflow(workflow_id: str, req: WorkflowRunRequest | None = None, async_run: bool = False):
    """Execute a workflow with optional inputs (supports async_run for non-blocking execution)."""
    try:
        inputs = req.inputs if req else {}
        use_async = bool(async_run or (req.async_run if req else False))
        if use_async:
            record = workflow_engine.start_execution_async(workflow_id, inputs)
        else:
            record = workflow_engine.start_execution(workflow_id, inputs)
        return {"ok": True, "execution": record.model_dump()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Execution error: {exc}")

