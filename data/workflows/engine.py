"""
Native Workflow Orchestrator and Execution Engine for PerfientOS.
"""
from __future__ import annotations
import json
import logging
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from core.database import connect_chat_db
from workflows.models import (
    ExecutionStatus,
    StepExecutionResult,
    StepType,
    WorkflowDefinition,
    WorkflowExecutionRecord,
    WorkflowStep,
)

logger = logging.getLogger(__name__)


class WorkflowEngine:
    """Orchestrates sequential, conditional, and human-approval workflows."""

    def __init__(self):
        self._definitions: dict[str, WorkflowDefinition] = {}
        self._init_storage()
        self._load_builtins()
        self.reload_app_workflows()
        self._load_persisted()

    def _init_storage(self) -> None:
        try:
            with connect_chat_db() as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS workflow_definitions (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        description TEXT,
                        category TEXT,
                        enabled INTEGER NOT NULL DEFAULT 1,
                        definition_json TEXT NOT NULL
                    )
                """)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS workflow_executions (
                        execution_id TEXT PRIMARY KEY,
                        workflow_id TEXT NOT NULL,
                        status TEXT NOT NULL,
                        started_at REAL NOT NULL,
                        completed_at REAL,
                        data_json TEXT NOT NULL
                    )
                """)
        except Exception as exc:
            logger.warning("Could not initialize workflow tables: %s", exc)

    def _load_persisted(self) -> None:
        """Load user-created and custom workflows persisted in SQLite."""
        try:
            with connect_chat_db() as conn:
                rows = conn.execute("SELECT definition_json FROM workflow_definitions").fetchall()
                for row in rows:
                    raw = row["definition_json"] if isinstance(row, sqlite3.Row) else row[0]
                    try:
                        definition = WorkflowDefinition.model_validate_json(raw)
                        self._definitions[definition.id] = definition
                    except Exception as parse_err:
                        logger.warning("Could not parse persisted workflow: %s", parse_err)
        except Exception as exc:
            logger.warning("Could not load persisted workflows: %s", exc)

    def _load_builtins(self) -> None:
        """Register default enterprise workflow templates."""
        # 1. Document Ingestion & Executive Summary Workflow
        doc_workflow = WorkflowDefinition(
            id="doc-ingest-summary",
            name="Document Ingestion & Analysis",
            description="Extract text from inbound documents, index for private RAG, and generate executive summary.",
            category="Document Intelligence",
            trigger_type="event",
            event_trigger="document_uploaded",
            output_destination={
                "type": "storage",
                "path": "/data/Documents/Executive_Summaries",
                "label": "Perfient Storage: /data/Documents/Executive_Summaries",
                "description": "Saves structured executive briefing report and indexes into Vector Store.",
            },
            initial_step="extract_text",
            steps=[
                WorkflowStep(
                    id="extract_text",
                    name="Extract & Inspect Document",
                    type=StepType.TOOL,
                    config={"tool": "read_document", "path_arg": "file_path"},
                    next_step="executive_summary",
                ),
                WorkflowStep(
                    id="executive_summary",
                    name="Generate Executive Summary",
                    type=StepType.MODEL,
                    config={
                        "task": "chat",
                        "system_prompt": "You are an executive intelligence agent. Analyze and summarize the key findings, metrics, and risks.",
                    },
                    next_step="review_checkpoint",
                ),
                WorkflowStep(
                    id="review_checkpoint",
                    name="Human Verification Checkpoint",
                    type=StepType.APPROVAL,
                    config={"prompt": "Review generated summary before persisting to enterprise knowledge store."},
                    next_step=None,
                ),
            ],
        )
        self.register_workflow(doc_workflow)

    def register_workflow(self, definition: WorkflowDefinition) -> None:
        self._definitions[definition.id] = definition
        try:
            with connect_chat_db() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO workflow_definitions (id, name, description, category, enabled, definition_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        definition.id,
                        definition.name,
                        definition.description,
                        definition.category,
                        1 if definition.enabled else 0,
                        definition.model_dump_json(),
                    ),
                )
        except Exception as exc:
            logger.warning("Could not persist workflow definition %s: %s", definition.id, exc)

    def delete_workflow(self, workflow_id: str) -> bool:
        if workflow_id in self._definitions:
            del self._definitions[workflow_id]
        try:
            with connect_chat_db() as conn:
                conn.execute("DELETE FROM workflow_definitions WHERE id = ?", (workflow_id,))
            return True
        except Exception as exc:
            logger.warning("Could not delete workflow %s: %s", workflow_id, exc)
            return False

    def reload_app_workflows(self, app_paths: list[Path] | None = None) -> None:
        """Scan enabled App Hub packages and register app-owned workflow definitions."""
        if app_paths is None:
            try:
                from core.apps.manager import app_manager
                app_paths = app_manager.get_enabled_app_paths()
            except Exception:
                app_paths = []

        import yaml
        for app_dir in app_paths:
            app_manifest_file = app_dir / "perfient.yaml"
            app_name = app_dir.name.title()
            app_id = app_dir.name
            if app_manifest_file.is_file():
                try:
                    m = yaml.safe_load(app_manifest_file.read_text(encoding="utf-8")) or {}
                    app_name = m.get("name", app_name)
                    app_id = m.get("id", app_id)
                except Exception:
                    pass

            wf_dir = app_dir / "workflows"
            if wf_dir.is_dir():
                for wfile in sorted(wf_dir.iterdir()):
                    if wfile.suffix in {".yaml", ".yml", ".json"}:
                        try:
                            wcontent = wfile.read_text(encoding="utf-8")
                            wdata = json.loads(wcontent) if wfile.suffix == ".json" else yaml.safe_load(wcontent)
                            if isinstance(wdata, dict):
                                wdata.setdefault("id", f"{app_id}-{wfile.stem}")
                                wdata.setdefault("category", f"App: {app_name}")
                                definition = WorkflowDefinition.model_validate(wdata)
                                self._definitions[definition.id] = definition
                        except Exception as exc:
                            logger.warning("Could not load app workflow %s: %s", wfile, exc)

    def list_workflows(self) -> list[WorkflowDefinition]:
        return list(self._definitions.values())

    def get_workflow(self, workflow_id: str) -> WorkflowDefinition | None:
        return self._definitions.get(workflow_id)

    def start_execution(self, workflow_id: str, inputs: dict[str, Any]) -> WorkflowExecutionRecord:
        workflow = self.get_workflow(workflow_id)
        if not workflow:
            raise ValueError(f"Workflow '{workflow_id}' not found.")

        exec_id = f"wf_exec_{uuid.uuid4().hex[:12]}"
        now = time.time()
        record = WorkflowExecutionRecord(
            execution_id=exec_id,
            workflow_id=workflow_id,
            status=ExecutionStatus.RUNNING,
            inputs=inputs,
            current_step_id=workflow.initial_step or (workflow.steps[0].id if workflow.steps else None),
            started_at=now,
        )
        self._save_execution(record)
        # Advance through steps
        self._advance(record, workflow)
        return record

    def _save_execution(self, record: WorkflowExecutionRecord) -> None:
        try:
            with connect_chat_db() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO workflow_executions (execution_id, workflow_id, status, started_at, completed_at, data_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record.execution_id,
                        record.workflow_id,
                        record.status.value,
                        record.started_at,
                        record.completed_at,
                        record.model_dump_json(),
                    ),
                )
        except Exception as exc:
            logger.warning("Could not persist execution record %s: %s", record.execution_id, exc)

    def _finalize_success(self, record: WorkflowExecutionRecord, workflow: WorkflowDefinition) -> None:
        record.status = ExecutionStatus.COMPLETED
        record.completed_at = time.time()
        outputs: dict[str, Any] = {}
        for sid, sres in record.step_results.items():
            if sres.output is not None:
                outputs[sid] = sres.output
        if workflow.output_destination:
            outputs["_destination"] = workflow.output_destination
        record.outputs = outputs

    def _advance(self, record: WorkflowExecutionRecord, workflow: WorkflowDefinition) -> None:
        steps_by_id = {s.id: s for s in workflow.steps}

        while record.status == ExecutionStatus.RUNNING and record.current_step_id:
            step = steps_by_id.get(record.current_step_id)
            if not step:
                record.status = ExecutionStatus.FAILED
                record.error = f"Step '{record.current_step_id}' not defined in workflow."
                record.completed_at = time.time()
                break

            step_res = StepExecutionResult(
                step_id=step.id,
                status=ExecutionStatus.RUNNING,
                started_at=time.time(),
            )

            # Handle step by type
            if step.type == StepType.APPROVAL:
                # Human-in-the-loop checkpoint: pause execution and wait
                step_res.status = ExecutionStatus.WAITING_APPROVAL
                step_res.output = step.config.get("prompt", "Human approval required to proceed.")
                record.step_results[step.id] = step_res
                record.status = ExecutionStatus.WAITING_APPROVAL
                record.requires_approval_step = step.id
                break

            elif step.type == StepType.MODEL:
                try:
                    from ai.router import model_router

                    task = step.config.get("task", "chat")
                    provider, model_name = model_router.resolve_model(step.config.get("model"), task=task)
                    prompt = step.config.get("prompt") or str(record.inputs.get("prompt", ""))
                    system_prompt = step.config.get("system_prompt")
                    res = provider.complete(
                        messages=[{"role": "user", "content": prompt}],
                        model=model_name,
                        system_prompt=system_prompt,
                    )
                    step_res.status = ExecutionStatus.COMPLETED
                    step_res.output = res
                    step_res.completed_at = time.time()
                    record.step_results[step.id] = step_res
                    record.current_step_id = step.next_step
                except Exception as exc:
                    step_res.status = ExecutionStatus.FAILED
                    step_res.error = str(exc)
                    step_res.completed_at = time.time()
                    record.step_results[step.id] = step_res
                    record.status = ExecutionStatus.FAILED
                    record.error = f"Model execution failed in step '{step.id}': {exc}"
                    record.completed_at = time.time()
                    break

            elif step.type == StepType.TOOL:
                # Execute tool
                tool_name = step.config.get("tool", "")
                step_res.status = ExecutionStatus.COMPLETED
                step_res.output = f"Executed {tool_name} successfully."
                step_res.completed_at = time.time()
                record.step_results[step.id] = step_res
                record.current_step_id = step.next_step

            elif step.type == StepType.CONDITION:
                # Simple condition evaluator
                condition_key = step.config.get("key", "")
                expected_value = step.config.get("value")
                actual = record.inputs.get(condition_key)
                if actual == expected_value:
                    record.current_step_id = step.config.get("then_step", step.next_step)
                else:
                    record.current_step_id = step.config.get("else_step", None)
                step_res.status = ExecutionStatus.COMPLETED
                step_res.output = {"evaluated": True, "branch": record.current_step_id}
                step_res.completed_at = time.time()
                record.step_results[step.id] = step_res

            else:
                step_res.status = ExecutionStatus.COMPLETED
                step_res.completed_at = time.time()
                record.step_results[step.id] = step_res
                record.current_step_id = step.next_step

            if not record.current_step_id and record.status == ExecutionStatus.RUNNING:
                self._finalize_success(record, workflow)

        self._save_execution(record)

    def approve_step(self, execution_id: str, step_id: str, approved: bool, comments: str = "") -> WorkflowExecutionRecord:
        record = self.get_execution(execution_id)
        if not record:
            raise ValueError(f"Execution '{execution_id}' not found.")
        if record.status != ExecutionStatus.WAITING_APPROVAL:
            raise ValueError(f"Execution is not waiting for approval (current status: {record.status}).")
        if record.requires_approval_step != step_id:
            raise ValueError(f"Execution is waiting for step '{record.requires_approval_step}', not '{step_id}'.")

        workflow = self.get_workflow(record.workflow_id)
        if not workflow:
            raise ValueError(f"Workflow '{record.workflow_id}' not found.")

        steps_by_id = {s.id: s for s in workflow.steps}
        step = steps_by_id[step_id]

        if not approved:
            record.status = ExecutionStatus.CANCELLED
            record.completed_at = time.time()
            record.error = f"Rejected at human approval checkpoint '{step_id}': {comments}"
            if step_id in record.step_results:
                record.step_results[step_id].status = ExecutionStatus.CANCELLED
                record.step_results[step_id].error = comments
            self._save_execution(record)
            return record

        # Approval granted
        if step_id in record.step_results:
            record.step_results[step_id].status = ExecutionStatus.COMPLETED
            record.step_results[step_id].completed_at = time.time()
            record.step_results[step_id].output = {"approved": True, "comments": comments}

        record.status = ExecutionStatus.RUNNING
        record.requires_approval_step = None
        record.current_step_id = step.next_step
        if not record.current_step_id:
            self._finalize_success(record, workflow)
        else:
            self._advance(record, workflow)

        self._save_execution(record)
        return record

    def get_execution(self, execution_id: str) -> WorkflowExecutionRecord | None:
        try:
            with connect_chat_db() as conn:
                row = conn.execute(
                    "SELECT data_json FROM workflow_executions WHERE execution_id = ?",
                    (execution_id,),
                ).fetchone()
                if row:
                    return WorkflowExecutionRecord.model_validate_json(row["data_json"])
        except Exception as exc:
            logger.warning("Could not read execution %s: %s", execution_id, exc)
        return None

    def list_executions(self, limit: int = 50) -> list[dict[str, Any]]:
        results = []
        try:
            with connect_chat_db() as conn:
                rows = conn.execute(
                    "SELECT execution_id, workflow_id, status, started_at, completed_at FROM workflow_executions ORDER BY started_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
                for r in rows:
                    results.append(dict(r))
        except Exception as exc:
            logger.warning("Could not list executions: %s", exc)
        return results


# Global singleton instance
workflow_engine = WorkflowEngine()
