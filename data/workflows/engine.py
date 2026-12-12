"""
Native Workflow Orchestrator and Execution Engine for PerfientOS.
"""
from __future__ import annotations
from datetime import datetime, timezone, tzinfo
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

try:
    from zoneinfo import ZoneInfo
except Exception:
    ZoneInfo = None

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

_CRON_MACROS = {
    "@hourly": "0 * * * *",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@weekly": "0 0 * * 0",
    "@monthly": "0 0 1 * *",
}
_MONTH_NAMES = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_DOW_NAMES = {
    "sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6,
}


def _parse_cron_token(token: str, min_val: int, max_val: int, name_map: dict[str, int] | None = None) -> int | None:
    cleaned = token.strip().lower()
    if name_map and cleaned in name_map:
        return name_map[cleaned]
    if not cleaned.isdigit():
        return None
    val = int(cleaned)
    if val < min_val or val > max_val:
        return None
    return val


def _parse_cron_field(
    field: str,
    min_val: int,
    max_val: int,
    *,
    name_map: dict[str, int] | None = None,
    wrap_seven_to_zero: bool = False,
) -> tuple[bool, set[int]] | None:
    raw = field.strip()
    if not raw:
        return None
    if raw == "*":
        return (True, set(range(min_val, 7 if wrap_seven_to_zero else max_val + 1)))

    values: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            return None
        step = 1
        if "/" in part:
            base, step_str = part.split("/", 1)
            if not step_str.strip().isdigit():
                return None
            step = int(step_str.strip())
            if step <= 0:
                return None
        else:
            base = part

        if base == "*":
            start, end = min_val, max_val
        elif "-" in base:
            lo_str, hi_str = base.split("-", 1)
            lo = _parse_cron_token(lo_str, min_val, max_val, name_map)
            hi = _parse_cron_token(hi_str, min_val, max_val, name_map)
            if lo is None or hi is None or lo > hi:
                return None
            start, end = lo, hi
        else:
            single = _parse_cron_token(base, min_val, max_val, name_map)
            if single is None:
                return None
            if "/" in part:
                start, end = single, max_val
            else:
                values.add(0 if (wrap_seven_to_zero and single == 7) else single)
                continue

        for n in range(start, end + 1, step):
            values.add(0 if (wrap_seven_to_zero and n == 7) else n)

    return (False, values)


def cron_matches(expr: str, dt: datetime) -> bool:
    """Return True if a standard 5-field cron expression matches `dt`."""
    cleaned = " ".join(str(expr or "").strip().split())
    if not cleaned:
        return False
    cleaned = _CRON_MACROS.get(cleaned.lower(), cleaned)
    parts = cleaned.split(" ")
    if len(parts) != 5:
        return False

    minute_parsed = _parse_cron_field(parts[0], 0, 59)
    hour_parsed = _parse_cron_field(parts[1], 0, 23)
    dom_parsed = _parse_cron_field(parts[2], 1, 31)
    month_parsed = _parse_cron_field(parts[3], 1, 12, name_map=_MONTH_NAMES)
    dow_parsed = _parse_cron_field(parts[4], 0, 7, name_map=_DOW_NAMES, wrap_seven_to_zero=True)
    if not all((minute_parsed, hour_parsed, dom_parsed, month_parsed, dow_parsed)):
        return False

    assert minute_parsed and hour_parsed and dom_parsed and month_parsed and dow_parsed
    if dt.minute not in minute_parsed[1] or dt.hour not in hour_parsed[1] or dt.month not in month_parsed[1]:
        return False

    cron_dow = (dt.weekday() + 1) % 7  # Python Mon=0..Sun=6 -> Cron Sun=0..Sat=6
    dom_wild, dom_vals = dom_parsed
    dow_wild, dow_vals = dow_parsed
    if not dom_wild and not dow_wild:
        return (dt.day in dom_vals) or (cron_dow in dow_vals)
    return (dt.day in dom_vals) and (cron_dow in dow_vals)


def _load_zoneinfo(tz_name: str) -> tzinfo | None:
    cleaned = str(tz_name or "").strip()
    if not cleaned or ZoneInfo is None:
        return None
    try:
        return ZoneInfo(cleaned)
    except Exception:
        pass
    rel = cleaned.lstrip("/")
    if ".." in Path(rel).parts:
        return None
    for base in (Path("/host-root/usr/share/zoneinfo"), Path("/usr/share/zoneinfo")):
        cand = base / rel
        if cand.is_file():
            try:
                with cand.open("rb") as fh:
                    return ZoneInfo.from_file(fh, key=cleaned)
            except Exception:
                continue
    return None


def resolve_scheduler_timezone() -> tuple[tzinfo, str]:
    """Resolve the Box host's local timezone (even inside slim containers without tzdata)."""
    for env_key in ("PERFIENT_TIMEZONE", "TZ"):
        env_tz = (os.environ.get(env_key) or "").strip()
        if env_tz:
            zi = _load_zoneinfo(env_tz)
            if zi is not None:
                return zi, env_tz

    for tz_file in (Path("/host-root/etc/timezone"), Path("/etc/timezone")):
        try:
            if tz_file.is_file():
                tz_name = tz_file.read_text(encoding="utf-8", errors="ignore").strip()
                if tz_name:
                    zi = _load_zoneinfo(tz_name)
                    if zi is not None:
                        return zi, tz_name
        except Exception:
            pass

    for localtime_file in (Path("/host-root/etc/localtime"), Path("/etc/localtime")):
        try:
            if localtime_file.is_symlink():
                raw_target = os.readlink(localtime_file).replace("\\", "/")
                if "/zoneinfo/" in raw_target:
                    tz_name = raw_target.split("/zoneinfo/", 1)[1].strip("/")
                    zi = _load_zoneinfo(tz_name)
                    if zi is not None:
                        return zi, tz_name
            if localtime_file.is_file() and ZoneInfo is not None:
                tz_label = "Host Localtime" if str(localtime_file).startswith("/host-root") else "Localtime"
                with localtime_file.open("rb") as fh:
                    return ZoneInfo.from_file(fh, key=tz_label), tz_label
        except Exception:
            pass

    try:
        local_dt = datetime.now().astimezone()
        if local_dt.tzinfo is not None:
            return local_dt.tzinfo, str(local_dt.tzname() or "local")
    except Exception:
        pass
    return timezone.utc, "UTC"


class WorkflowEngine:
    """Orchestrates sequential, conditional, and human-approval workflows."""

    def __init__(self):
        self._definitions: dict[str, WorkflowDefinition] = {}
        self._deleted_workflow_ids: set[str] = set()
        self._schedule_lock = threading.Lock()
        self._chat_publish_lock = threading.Lock()
        self._last_schedule_slots: dict[str, str] = {}
        self._active_scheduled_runs: set[str] = set()
        self._scheduler_stop_event = threading.Event()
        self._scheduler_thread: threading.Thread | None = None
        self._init_storage()
        self._load_deleted_tombstones()
        self._load_schedule_runs()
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
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS workflow_deleted_tombstones (
                        id TEXT PRIMARY KEY,
                        deleted_at REAL NOT NULL
                    )
                """)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS workflow_schedule_runs (
                        workflow_id TEXT PRIMARY KEY,
                        last_slot TEXT NOT NULL,
                        last_triggered_at REAL NOT NULL
                    )
                """)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS chats (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        messages TEXT NOT NULL,
                        updated_at REAL NOT NULL,
                        project TEXT DEFAULT '',
                        agent_id TEXT DEFAULT 'general',
                        unread_count INTEGER NOT NULL DEFAULT 0
                    )
                """)
                try:
                    conn.execute("ALTER TABLE chats ADD COLUMN agent_id TEXT DEFAULT 'general'")
                except Exception:
                    pass
                try:
                    conn.execute("ALTER TABLE chats ADD COLUMN unread_count INTEGER NOT NULL DEFAULT 0")
                except Exception:
                    pass
        except Exception as exc:
            logger.warning("Could not initialize workflow tables: %s", exc)

    def _load_deleted_tombstones(self) -> None:
        try:
            with connect_chat_db() as conn:
                rows = conn.execute("SELECT id FROM workflow_deleted_tombstones").fetchall()
                self._deleted_workflow_ids = {
                    str(row["id"] if isinstance(row, sqlite3.Row) else row[0])
                    for row in rows
                    if (row["id"] if isinstance(row, sqlite3.Row) else row[0])
                }
        except Exception as exc:
            logger.warning("Could not load workflow tombstones: %s", exc)

    def _load_schedule_runs(self) -> None:
        try:
            with connect_chat_db() as conn:
                rows = conn.execute("SELECT workflow_id, last_slot FROM workflow_schedule_runs").fetchall()
                with self._schedule_lock:
                    for row in rows:
                        wf_id = row["workflow_id"] if isinstance(row, sqlite3.Row) else row[0]
                        slot = row["last_slot"] if isinstance(row, sqlite3.Row) else row[1]
                        if wf_id and slot:
                            self._last_schedule_slots[str(wf_id)] = str(slot)
        except Exception as exc:
            logger.warning("Could not load workflow schedule history: %s", exc)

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
        if "doc-ingest-summary" in self._deleted_workflow_ids:
            return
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
        self._deleted_workflow_ids.discard(definition.id)
        try:
            with connect_chat_db() as conn:
                conn.execute(
                    "DELETE FROM workflow_deleted_tombstones WHERE id = ?",
                    (definition.id,),
                )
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
        existed = workflow_id in self._definitions
        self._definitions.pop(workflow_id, None)
        with self._schedule_lock:
            self._last_schedule_slots.pop(workflow_id, None)
        try:
            with connect_chat_db() as conn:
                cur = conn.execute("DELETE FROM workflow_definitions WHERE id = ?", (workflow_id,))
                if cur.rowcount > 0:
                    existed = True
                conn.execute("DELETE FROM workflow_schedule_runs WHERE workflow_id = ?", (workflow_id,))
                if not existed:
                    return False
                self._deleted_workflow_ids.add(workflow_id)
                conn.execute(
                    "INSERT OR REPLACE INTO workflow_deleted_tombstones (id, deleted_at) VALUES (?, ?)",
                    (workflow_id, time.time()),
                )
            try:
                from workflows.script_importer import get_workflow_scripts_root

                scripts_root = get_workflow_scripts_root().resolve()
                script_dir = (scripts_root / workflow_id).resolve()
                script_dir.relative_to(scripts_root)
                if script_dir.is_dir():
                    shutil.rmtree(script_dir, ignore_errors=True)
            except Exception as cleanup_exc:
                logger.warning("Could not remove script directory for workflow %s: %s", workflow_id, cleanup_exc)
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
                                if definition.id in self._deleted_workflow_ids:
                                    continue
                                self._definitions[definition.id] = definition
                        except Exception as exc:
                            logger.warning("Could not load app workflow %s: %s", wfile, exc)

    def list_workflows(self) -> list[WorkflowDefinition]:
        return list(self._definitions.values())

    def get_workflow(self, workflow_id: str) -> WorkflowDefinition | None:
        return self._definitions.get(workflow_id)

    def _create_execution_record(
        self, workflow_id: str, inputs: dict[str, Any]
    ) -> tuple[WorkflowDefinition, WorkflowExecutionRecord]:
        workflow = self.get_workflow(workflow_id)
        if not workflow:
            raise ValueError(f"Workflow '{workflow_id}' not found.")

        exec_id = f"wf_exec_{uuid.uuid4().hex[:12]}"
        now = time.time()
        merged_inputs: dict[str, Any] = dict(workflow.default_inputs or {})
        if inputs:
            merged_inputs.update(inputs)
        record = WorkflowExecutionRecord(
            execution_id=exec_id,
            workflow_id=workflow_id,
            status=ExecutionStatus.RUNNING,
            inputs=merged_inputs,
            current_step_id=workflow.initial_step or (workflow.steps[0].id if workflow.steps else None),
            started_at=now,
        )
        self._save_execution(record)
        return workflow, record

    def start_execution(self, workflow_id: str, inputs: dict[str, Any]) -> WorkflowExecutionRecord:
        workflow, record = self._create_execution_record(workflow_id, inputs)
        # Advance through steps
        self._advance(record, workflow)
        return record

    def start_execution_async(self, workflow_id: str, inputs: dict[str, Any]) -> WorkflowExecutionRecord:
        """Persist a running execution record immediately and advance steps in a background thread."""
        workflow, record = self._create_execution_record(workflow_id, inputs)
        initial_snapshot = record.model_copy(deep=True)

        def _run_bg() -> None:
            try:
                self._advance(record, workflow)
            except Exception as exc:
                logger.exception("Unhandled error in async workflow execution %s", record.execution_id)
                record.status = ExecutionStatus.FAILED
                record.error = str(exc)
                record.completed_at = time.time()
                if not record.chat_id:
                    self._publish_execution_chat(record, workflow)
                self._save_execution(record)

        thread = threading.Thread(
            target=_run_bg,
            name=f"workflow-run-{record.execution_id}",
            daemon=True,
        )
        thread.start()
        return initial_snapshot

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
        self._publish_execution_chat(record, workflow)

    def _format_workflow_outcome_markdown(
        self,
        record: WorkflowExecutionRecord,
        workflow: WorkflowDefinition,
        *,
        now_local: datetime | None = None,
    ) -> str:
        if now_local is None:
            tz, _ = resolve_scheduler_timezone()
            now_local = datetime.now(tz)
        completed_str = now_local.strftime("%Y-%m-%d %H:%M %Z").strip()

        # Check if a step (such as comm_hub_build_knowledge_base) produced full digest_markdown
        digest_md = ""
        kb_dir = ""
        files_written: list[str] = []
        for sres in record.step_results.values():
            if isinstance(sres.output, dict) and isinstance(sres.output.get("digest_markdown"), str):
                cand = sres.output["digest_markdown"].strip()
                if cand:
                    digest_md = cand
                    kb_dir = str(sres.output.get("kb_directory") or "").strip()
                    files_written = [str(f) for f in (sres.output.get("files_written") or []) if f]

        if digest_md:
            parts = [digest_md]
            dest_path = str((workflow.output_destination or {}).get("path") or kb_dir or "").strip()
            saved_lines: list[str] = ["---", "", "## Saved Files", ""]
            if dest_path:
                saved_lines.append(f"- **Folder:** `{dest_path}`")
            if files_written:
                key_names = ("LATEST_DIGEST.md", "ACTION_ITEMS.md", "REMINDERS.md", "KNOWLEDGE_BASE_INDEX.md")
                present_keys = [name for name in key_names if any(fp.endswith(name) for fp in files_written)]
                kb_article_count = sum(1 for fp in files_written if "/knowledge/" in fp)
                summary_parts = [f"`{k}`" for k in present_keys]
                if kb_article_count:
                    summary_parts.append(f"{kb_article_count} KB article(s) in `knowledge/`")
                if summary_parts:
                    saved_lines.append(f"- **Updated:** {', '.join(summary_parts)}")
                else:
                    saved_lines.append(f"- **Files Written:** {len(files_written)} file(s)")

            sync_warnings: list[str] = []
            for sid, sres in record.step_results.items():
                if isinstance(sres.output, dict) and sres.output.get("status") == "warning":
                    err_msg = sres.output.get("error") or sres.output.get("detail")
                    if err_msg:
                        sync_warnings.append(f"- `{sid}`: {err_msg}")
            if sync_warnings:
                saved_lines.extend(["", "## Channel Sync Notices", "", *sync_warnings])

            if len(saved_lines) > 4:
                parts.append("\n".join(saved_lines))

            if record.error:
                parts.append(f"## Error\n\n{record.error}")
            return "\n\n".join(parts)

        trigger_label = (
            f"Scheduled (`{record.inputs.get('_schedule') or workflow.schedule}`)"
            if (record.inputs or {}).get("_trigger") == "scheduled"
            else "Manual"
        )
        lines = [
            f"# ⚡ {workflow.name}",
            "",
            f"- **Workflow ID:** `{workflow.id}`",
            f"- **Execution ID:** `{record.execution_id}`",
            f"- **Status:** `{record.status.value}`",
            f"- **Trigger:** {trigger_label}",
            f"- **Completed:** {completed_str}",
        ]
        dest = workflow.output_destination or {}
        if isinstance(dest, dict) and (dest.get("label") or dest.get("path")):
            lines.append(f"- **Outcome Destination:** {dest.get('label') or dest.get('path')}")

        if record.error:
            lines.extend(["", "## Error", "", record.error])

        step_order = [s.id for s in workflow.steps]
        for extra_sid in record.step_results:
            if extra_sid not in step_order:
                step_order.append(extra_sid)
        steps_by_id = {s.id: s for s in workflow.steps}

        lines.extend(["", "## Step Outcomes", ""])
        any_step = False
        for sid in step_order:
            sres = record.step_results.get(sid)
            if sres is None:
                continue
            any_step = True
            step_def = steps_by_id.get(sid)
            step_title = step_def.name if step_def else sid
            lines.append(f"### {step_title} (`{sres.status.value}`)")
            lines.append("")
            out = sres.output
            if out is not None:
                if isinstance(out, dict) and isinstance(out.get("content"), str) and out["content"].strip():
                    lines.append(out["content"].strip())
                elif isinstance(out, str):
                    lines.append(out.strip())
                else:
                    serialized = json.dumps(out, indent=2, ensure_ascii=False, default=str)
                    if len(serialized) > 6000:
                        serialized = serialized[:6000] + "\n... (truncated)"
                    lines.extend(["```json", serialized, "```"])
                lines.append("")
            if sres.error:
                lines.append(f"**Error:** {sres.error}")
                lines.append("")

        if not any_step:
            lines.append("No steps were executed.")

        return "\n".join(lines).strip()

    @staticmethod
    def _workflow_chat_id(workflow_id: str) -> str:
        """Return a deterministic RFC-4122 UUID for a workflow's persistent Chat thread."""
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"perfient:workflow-chat:{workflow_id}"))

    def _publish_execution_chat(
        self,
        record: WorkflowExecutionRecord,
        workflow: WorkflowDefinition,
    ) -> str | None:
        """Create or append to a persistent Chat entry containing the workflow execution outcome."""
        if record.chat_id:
            return record.chat_id

        tz, _ = resolve_scheduler_timezone()
        now_local = datetime.now(tz)
        ts = time.time()
        deterministic_id = self._workflow_chat_id(workflow.id)
        is_scheduled = (record.inputs or {}).get("_trigger") == "scheduled"
        run_stamp = now_local.strftime("%Y-%m-%d %H:%M %Z").strip()
        default_title = f"⚡ {workflow.name}"[:150]

        if is_scheduled:
            sched_expr = (record.inputs or {}).get("_schedule") or workflow.schedule or ""
            user_prompt = f"Scheduled run (`{sched_expr}`) of workflow: {workflow.name} ({run_stamp})"
        else:
            user_prompt = f"Run workflow: {workflow.name} ({run_stamp})"
        visible_inputs = {
            k: v for k, v in (record.inputs or {}).items()
            if not str(k).startswith("_") and v not in ("", None)
        }
        if visible_inputs:
            user_prompt += "\nInputs: " + json.dumps(visible_inputs, ensure_ascii=False, default=str)

        assistant_md = self._format_workflow_outcome_markdown(record, workflow, now_local=now_local)
        new_messages = [
            {
                "role": "user",
                "content": user_prompt,
                "attachments": [],
                "sources": [],
                "created_at": record.started_at or ts,
            },
            {
                "role": "assistant",
                "content": assistant_md,
                "attachments": [],
                "sources": [],
                "created_at": ts,
            },
        ]

        try:
            with self._chat_publish_lock:
                with connect_chat_db() as conn:
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS chats (
                            id TEXT PRIMARY KEY,
                            title TEXT NOT NULL,
                            messages TEXT NOT NULL,
                            updated_at REAL NOT NULL,
                            project TEXT DEFAULT '',
                            agent_id TEXT DEFAULT 'general',
                            unread_count INTEGER NOT NULL DEFAULT 0
                        )
                        """
                    )
                    cols = {r[1] for r in conn.execute("PRAGMA table_info(chats)").fetchall()}
                    if "agent_id" not in cols:
                        try:
                            conn.execute("ALTER TABLE chats ADD COLUMN agent_id TEXT DEFAULT 'general'")
                            cols.add("agent_id")
                        except Exception:
                            pass
                    if "unread_count" not in cols:
                        try:
                            conn.execute("ALTER TABLE chats ADD COLUMN unread_count INTEGER NOT NULL DEFAULT 0")
                            cols.add("unread_count")
                        except Exception:
                            pass

                    existing_row = conn.execute(
                        "SELECT id, title, messages, project, agent_id, COALESCE(unread_count, 0) FROM chats WHERE id = ?",
                        (deterministic_id,),
                    ).fetchone()
                    if existing_row is None:
                        prior_rows = conn.execute(
                            """
                            SELECT data_json FROM workflow_executions
                            WHERE workflow_id = ? AND execution_id != ?
                            ORDER BY started_at DESC
                            LIMIT 25
                            """,
                            (workflow.id, record.execution_id),
                        ).fetchall()
                        for prow in prior_rows:
                            try:
                                parsed = json.loads(prow[0]) if prow and prow[0] else {}
                            except Exception:
                                continue
                            prior_chat_id = parsed.get("chat_id") or (parsed.get("outputs") or {}).get("_chat_id")
                            if not prior_chat_id:
                                continue
                            cand_row = conn.execute(
                                "SELECT id, title, messages, project, agent_id, COALESCE(unread_count, 0) FROM chats WHERE id = ?",
                                (prior_chat_id,),
                            ).fetchone()
                            if cand_row is not None:
                                existing_row = cand_row
                                break

                    if existing_row is not None:
                        chat_id = existing_row[0]
                        existing_title = str(existing_row[1] or "").strip()
                        try:
                            parsed_msgs = json.loads(existing_row[2] or "[]")
                            existing_messages = parsed_msgs if isinstance(parsed_msgs, list) else []
                        except Exception:
                            existing_messages = []
                        messages = existing_messages + new_messages
                        legacy_prefix = f"⚡ {workflow.name} — "
                        if not existing_title or existing_title.startswith(legacy_prefix):
                            title = default_title
                        else:
                            title = existing_title[:150]
                        project = existing_row[3] if existing_row[3] is not None else ""
                        agent_id = existing_row[4] or "general"
                        unread_count = max(0, int(existing_row[5] or 0)) + 1
                    else:
                        chat_id = deterministic_id
                        title = default_title
                        messages = new_messages
                        project = ""
                        agent_id = "general"
                        unread_count = 1

                    serialized_messages = json.dumps(messages, ensure_ascii=False)
                    if "created_at" in cols:
                        conn.execute(
                            """
                            INSERT INTO chats (id, title, created_at, updated_at, messages, project, agent_id, unread_count)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(id) DO UPDATE SET
                                title=excluded.title,
                                messages=excluded.messages,
                                updated_at=excluded.updated_at,
                                project=excluded.project,
                                agent_id=excluded.agent_id,
                                unread_count=excluded.unread_count
                            """,
                            (chat_id, title, ts, ts, serialized_messages, project, agent_id, unread_count),
                        )
                    else:
                        conn.execute(
                            """
                            INSERT INTO chats (id, title, messages, updated_at, project, agent_id, unread_count)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(id) DO UPDATE SET
                                title=excluded.title,
                                messages=excluded.messages,
                                updated_at=excluded.updated_at,
                                project=excluded.project,
                                agent_id=excluded.agent_id,
                                unread_count=excluded.unread_count
                            """,
                            (chat_id, title, serialized_messages, ts, project, agent_id, unread_count),
                        )
            record.chat_id = chat_id
            record.outputs["_chat_id"] = chat_id
            record.outputs["_chat_title"] = title
            return chat_id
        except Exception as exc:
            logger.warning("Could not create chat for workflow execution %s: %s", record.execution_id, exc)
            return None

    def _resolve_tool_args(self, step: WorkflowStep, record: WorkflowExecutionRecord) -> dict[str, Any]:
        args: dict[str, Any] = dict(step.config.get("args") or {})
        for key in ("limit", "unread_only", "query", "account_id", "peer_number", "max_body_chars"):
            if key in step.config and step.config[key] is not None and key not in args:
                args[key] = step.config[key]
        for key, input_name in step.config.items():
            if key.endswith("_arg") and isinstance(input_name, str):
                param_name = key[:-4]
                if input_name in record.inputs and record.inputs[input_name] is not None:
                    val = record.inputs[input_name]
                    # Skip empty string overrides unless explicitly meaningful (e.g., query="")
                    if param_name == "account_id" and val == "":
                        continue
                    args[param_name] = val
        return args

    @staticmethod
    def _extract_comm_hub_inputs(
        step_results: dict[str, StepExecutionResult],
        *,
        email_step: str = "read_emails",
        whatsapp_step: str = "read_whatsapp_messages",
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
        emails: list[dict[str, Any]] = []
        if email_step in step_results and isinstance(step_results[email_step].output, dict):
            emails = list(step_results[email_step].output.get("emails") or [])

        whatsapp_messages: list[dict[str, Any]] = []
        if whatsapp_step in step_results and isinstance(step_results[whatsapp_step].output, dict):
            whatsapp_messages = list(step_results[whatsapp_step].output.get("messages") or [])

        warnings: list[str] = []
        for sid in ("sync_email_accounts", "sync_whatsapp_accounts", email_step, whatsapp_step):
            res = step_results.get(sid)
            if res and isinstance(res.output, dict) and res.output.get("status") == "warning":
                err = res.output.get("error") or res.output.get("detail")
                if err:
                    warnings.append(f"{sid}: {err}")

        sync_info = {
            "sync_email": step_results["sync_email_accounts"].output if "sync_email_accounts" in step_results else None,
            "sync_whatsapp": step_results["sync_whatsapp_accounts"].output if "sync_whatsapp_accounts" in step_results else None,
            "warnings": warnings,
        }
        return emails, whatsapp_messages, sync_info

    def _build_step_context(self, step: WorkflowStep, record: WorkflowExecutionRecord) -> str:
        include_steps = step.config.get("include_step_outputs")
        if not include_steps:
            return ""
        if isinstance(include_steps, str):
            include_steps = [include_steps]
        if not isinstance(include_steps, list):
            return ""

        outputs_map: dict[str, Any] = {}
        for sid in include_steps:
            if sid in record.step_results and record.step_results[sid].output is not None:
                outputs_map[sid] = record.step_results[sid].output

        if not outputs_map:
            return ""

        comm_step_keys = {"sync_email_accounts", "sync_whatsapp_accounts", "read_emails", "read_whatsapp_messages"}
        if any(k in comm_step_keys for k in outputs_map):
            from workflows.comm_hub_intelligence import format_communications_for_prompt

            return format_communications_for_prompt(outputs_map)

        return "## Prior Step Outputs\n" + json.dumps(outputs_map, indent=2, ensure_ascii=False, default=str)[:16000]

    def _execute_tool_step(
        self,
        step: WorkflowStep,
        record: WorkflowExecutionRecord,
        workflow: WorkflowDefinition,
    ) -> tuple[ExecutionStatus, Any, str | None]:
        tool_name = str(step.config.get("tool") or "").strip()
        continue_on_error = bool(step.config.get("continue_on_error", False))
        args = self._resolve_tool_args(step, record)

        comm_hub_tools = {
            "sync_inbox",
            "sync_whatsapp",
            "list_email_accounts",
            "list_whatsapp_accounts",
            "read_inbox_emails",
            "read_comm_hub_emails",
            "read_whatsapp_messages",
        }

        if tool_name in comm_hub_tools:
            from workflows.comm_hub_intelligence import get_comm_hub_module

            mod = get_comm_hub_module()
            if not mod:
                err = "Communication Hub app module is unavailable."
                if continue_on_error:
                    return ExecutionStatus.COMPLETED, {"status": "warning", "tool": tool_name, "error": err}, None
                return ExecutionStatus.FAILED, None, err

            try:
                if tool_name == "sync_inbox":
                    res = mod.sync_inbox_direct(
                        limit=int(args.get("limit", 30)),
                        account_id=args.get("account_id"),
                    )
                elif tool_name == "sync_whatsapp":
                    res = mod.sync_whatsapp_direct(
                        limit=int(args.get("limit", 30)),
                        account_id=args.get("account_id"),
                    )
                elif tool_name == "list_email_accounts":
                    res = mod.list_email_accounts_direct()
                elif tool_name == "list_whatsapp_accounts":
                    res = mod.list_whatsapp_accounts_direct()
                elif tool_name == "read_inbox_emails":
                    res = mod.list_inbox_emails_direct(
                        unread_only=bool(args.get("unread_only", False)),
                        query=str(args.get("query") or ""),
                        limit=int(args.get("limit", 50)),
                        account_id=args.get("account_id"),
                    )
                elif tool_name == "read_comm_hub_emails":
                    if hasattr(mod, "read_inbox_emails_full_direct"):
                        res = mod.read_inbox_emails_full_direct(
                            unread_only=bool(args.get("unread_only", False)),
                            query=str(args.get("query") or ""),
                            limit=int(args.get("limit", 30)),
                            account_id=args.get("account_id"),
                            max_body_chars=int(args.get("max_body_chars", 2000)),
                        )
                    else:
                        res = mod.list_inbox_emails_direct(
                            unread_only=bool(args.get("unread_only", False)),
                            query=str(args.get("query") or ""),
                            limit=int(args.get("limit", 30)),
                            account_id=args.get("account_id"),
                        )
                elif tool_name == "read_whatsapp_messages":
                    res = mod.read_whatsapp_messages_direct(
                        unread_only=bool(args.get("unread_only", False)),
                        query=str(args.get("query") or ""),
                        limit=int(args.get("limit", 50)),
                        account_id=args.get("account_id"),
                        peer_number=str(args.get("peer_number") or ""),
                    )
                else:
                    res = {}

                if isinstance(res, dict) and (res.get("status") == "error" or "error" in res):
                    err = str(res.get("error") or res.get("detail") or f"{tool_name} returned an error.")
                    if continue_on_error:
                        return (
                            ExecutionStatus.COMPLETED,
                            {"status": "warning", "tool": tool_name, "error": err, "raw": res},
                            None,
                        )
                    return ExecutionStatus.FAILED, res, err

                return ExecutionStatus.COMPLETED, res, None
            except Exception as exc:
                err = str(exc)
                if continue_on_error:
                    return ExecutionStatus.COMPLETED, {"status": "warning", "tool": tool_name, "error": err}, None
                return ExecutionStatus.FAILED, None, err

        if tool_name == "comm_hub_build_knowledge_base":
            try:
                from workflows.comm_hub_intelligence import (
                    build_deterministic_digest,
                    parse_analysis_payload,
                    persist_and_index_knowledge_base,
                )

                source_step = str(step.config.get("source_step") or "analyze_communications")
                email_step = str(step.config.get("email_step") or "read_emails")
                whatsapp_step = str(step.config.get("whatsapp_step") or "read_whatsapp_messages")

                emails, wa_msgs, sync_info = self._extract_comm_hub_inputs(
                    record.step_results,
                    email_step=email_step,
                    whatsapp_step=whatsapp_step,
                )

                raw_analysis = (
                    record.step_results[source_step].output if source_step in record.step_results else None
                )
                analysis = parse_analysis_payload(raw_analysis)
                if analysis is None:
                    analysis = build_deterministic_digest(emails, wa_msgs, sync_info=sync_info)

                dest_path = str(
                    record.inputs.get("destination_path")
                    or step.config.get("destination_path")
                    or (workflow.output_destination or {}).get("path")
                    or "Documents/Communication_Hub_KB"
                )
                kb_result = persist_and_index_knowledge_base(
                    analysis,
                    emails=emails,
                    whatsapp_messages=wa_msgs,
                    execution_id=record.execution_id,
                    destination_path=dest_path,
                    sync_info=sync_info,
                )
                return ExecutionStatus.COMPLETED, kb_result, None
            except Exception as exc:
                return ExecutionStatus.FAILED, None, f"Knowledge base build failed: {exc}"

        # Backward-compatible default for generic/mocked tools
        return ExecutionStatus.COMPLETED, f"Executed {tool_name} successfully.", None

    def _execute_python_step(
        self,
        step: WorkflowStep,
        record: WorkflowExecutionRecord,
        workflow: WorkflowDefinition,
    ) -> tuple[ExecutionStatus, Any, str | None]:
        from workflows.script_importer import get_workflow_scripts_root

        scripts_root = get_workflow_scripts_root().resolve()
        try:
            script_dir = (scripts_root / workflow.id).resolve()
            script_dir.relative_to(scripts_root)
        except ValueError:
            return ExecutionStatus.FAILED, None, f"Invalid script directory for workflow '{workflow.id}'."

        entrypoint = str(step.config.get("entrypoint") or "workflow.py").strip()
        try:
            script_path = (script_dir / entrypoint).resolve()
            script_path.relative_to(script_dir)
        except ValueError:
            return ExecutionStatus.FAILED, None, f"Invalid Python entrypoint path '{entrypoint}'."

        if not script_path.is_file():
            return ExecutionStatus.FAILED, None, f"Python workflow entrypoint not found: {entrypoint}"

        timeout_s = max(5, min(int(step.config.get("timeout_seconds") or step.timeout_seconds or 300), 1800))
        env: dict[str, str] = {}
        for key in ("PATH", "HOME", "USER", "LANG", "LC_ALL", "SYSTEMROOT", "TEMP", "TMP", "PATHEXT"):
            val = os.environ.get(key)
            if val is not None:
                env[key] = val

        py_paths = []
        deps_dir = script_dir / ".deps"
        if deps_dir.is_dir():
            py_paths.append(str(deps_dir))
        py_paths.append(str(script_dir))
        if os.environ.get("PYTHONPATH"):
            py_paths.append(os.environ["PYTHONPATH"])

        dest_path = str((workflow.output_destination or {}).get("path") or "/data/Documents/Workflow_Outcomes")
        env.update(
            {
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUNBUFFERED": "1",
                "PYTHONPATH": os.pathsep.join(py_paths),
                "PERFIENT_WORKFLOW_ID": workflow.id,
                "PERFIENT_EXECUTION_ID": record.execution_id,
                "PERFIENT_WORKFLOW_INPUTS": json.dumps(record.inputs or {}, default=str),
                "PERFIENT_OUTPUT_DIR": dest_path,
                "PERFIENT_API_BASE": os.environ.get("PERFIENT_API_BASE", "http://127.0.0.1:5001"),
            }
        )

        try:
            proc = subprocess.run(
                [sys.executable, str(script_path)],
                cwd=str(script_dir),
                input=json.dumps(record.inputs or {}, default=str),
                text=True,
                capture_output=True,
                timeout=timeout_s,
                env=env,
            )
            stdout_clean = (proc.stdout or "")[:65536].strip()
            stderr_clean = (proc.stderr or "")[:65536].strip()

            if proc.returncode == 0:
                if stdout_clean.startswith("{"):
                    try:
                        parsed = json.loads(stdout_clean)
                        if isinstance(parsed, dict) and isinstance(parsed.get("content"), str):
                            return ExecutionStatus.COMPLETED, parsed, None
                    except Exception:
                        pass
                return (
                    ExecutionStatus.COMPLETED,
                    {
                        "content": stdout_clean or "Python workflow script completed with no output.",
                        "stderr": stderr_clean,
                        "exit_code": 0,
                        "entrypoint": entrypoint,
                    },
                    None,
                )

            err_detail = stderr_clean or stdout_clean or f"Script exited with status {proc.returncode}"
            return (
                ExecutionStatus.FAILED,
                {
                    "exit_code": proc.returncode,
                    "stdout": stdout_clean,
                    "stderr": stderr_clean,
                    "entrypoint": entrypoint,
                },
                f"Python script exited with code {proc.returncode}: {err_detail[:1000]}",
            )
        except subprocess.TimeoutExpired:
            return ExecutionStatus.FAILED, None, f"Python workflow script timed out after {timeout_s}s."
        except Exception as exc:
            return ExecutionStatus.FAILED, None, f"Python workflow script failed: {exc}"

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
                    requested_model = record.inputs.get("model") or step.config.get("model")
                    provider, model_name = model_router.resolve_model(requested_model, task=task)
                    base_prompt = step.config.get("prompt") or str(record.inputs.get("prompt", ""))
                    step_context = self._build_step_context(step, record)
                    full_prompt = f"{base_prompt}\n\n{step_context}".strip() if step_context else base_prompt
                    system_prompt = step.config.get("system_prompt")
                    res = provider.complete(
                        messages=[{"role": "user", "content": full_prompt}],
                        model=model_name,
                        system_prompt=system_prompt,
                    )
                    raw_text = res.get("content", "") if isinstance(res, dict) else str(res or "")

                    if step.config.get("response_format") == "json":
                        from workflows.comm_hub_intelligence import build_deterministic_digest, parse_analysis_payload

                        parsed = parse_analysis_payload(raw_text)
                        if parsed is not None:
                            parsed["analysis_mode"] = "llm"
                            step_res.output = parsed
                        elif step.config.get("fallback_builder") == "comm_hub_digest":
                            emails, wa_msgs, sync_info = self._extract_comm_hub_inputs(record.step_results)
                            fallback = build_deterministic_digest(emails, wa_msgs, sync_info=sync_info)
                            if raw_text.strip():
                                fallback["summary"] = raw_text.strip()
                            fallback["analysis_mode"] = "hybrid_fallback"
                            step_res.output = fallback
                        else:
                            step_res.output = raw_text
                    else:
                        step_res.output = res

                    step_res.status = ExecutionStatus.COMPLETED
                    step_res.completed_at = time.time()
                    record.step_results[step.id] = step_res
                    record.current_step_id = step.next_step
                except Exception as exc:
                    if step.config.get("fallback_builder") == "comm_hub_digest":
                        from workflows.comm_hub_intelligence import build_deterministic_digest

                        emails, wa_msgs, sync_info = self._extract_comm_hub_inputs(record.step_results)
                        step_res.output = build_deterministic_digest(
                            emails, wa_msgs, sync_info=sync_info, llm_error=str(exc)
                        )
                        step_res.status = ExecutionStatus.COMPLETED
                        step_res.completed_at = time.time()
                        record.step_results[step.id] = step_res
                        record.current_step_id = step.next_step
                    else:
                        step_res.status = ExecutionStatus.FAILED
                        step_res.error = str(exc)
                        step_res.completed_at = time.time()
                        record.step_results[step.id] = step_res
                        if step.on_failure:
                            record.current_step_id = step.on_failure
                        else:
                            record.status = ExecutionStatus.FAILED
                            record.error = f"Model execution failed in step '{step.id}': {exc}"
                            record.completed_at = time.time()
                            break

            elif step.type == StepType.TOOL:
                status, output, err = self._execute_tool_step(step, record, workflow)
                step_res.status = status
                step_res.output = output
                step_res.error = err
                step_res.completed_at = time.time()
                record.step_results[step.id] = step_res
                if status == ExecutionStatus.FAILED:
                    if step.on_failure:
                        record.current_step_id = step.on_failure
                    else:
                        record.status = ExecutionStatus.FAILED
                        record.error = f"Tool execution failed in step '{step.id}': {err}"
                        record.completed_at = time.time()
                        break
                else:
                    record.current_step_id = step.next_step

            elif step.type == StepType.PYTHON:
                status, output, err = self._execute_python_step(step, record, workflow)
                step_res.status = status
                step_res.output = output
                step_res.error = err
                step_res.completed_at = time.time()
                record.step_results[step.id] = step_res
                if status == ExecutionStatus.FAILED:
                    if step.on_failure:
                        record.current_step_id = step.on_failure
                    else:
                        record.status = ExecutionStatus.FAILED
                        record.error = err or f"Python execution failed in step '{step.id}'"
                        record.completed_at = time.time()
                        break
                else:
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
            elif record.status == ExecutionStatus.RUNNING:
                # Persist intermediate progress so polling sees the current step while running
                self._save_execution(record)

        if not record.current_step_id and record.status == ExecutionStatus.RUNNING:
            self._finalize_success(record, workflow)

        if record.status == ExecutionStatus.FAILED and not record.chat_id:
            self._publish_execution_chat(record, workflow)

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
                    "SELECT execution_id, workflow_id, status, started_at, completed_at, data_json FROM workflow_executions ORDER BY started_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
                for r in rows:
                    row_dict = dict(r)
                    raw_data = row_dict.pop("data_json", None)
                    chat_id = None
                    if raw_data:
                        try:
                            parsed = json.loads(raw_data)
                            chat_id = parsed.get("chat_id") or (parsed.get("outputs") or {}).get("_chat_id")
                        except Exception:
                            chat_id = None
                    row_dict["chat_id"] = chat_id
                    results.append(row_dict)
        except Exception as exc:
            logger.warning("Could not list executions: %s", exc)
        return results

    def delete_execution(self, execution_id: str) -> bool:
        """Delete a single workflow execution record."""
        try:
            with connect_chat_db() as conn:
                cur = conn.execute(
                    "DELETE FROM workflow_executions WHERE execution_id = ?",
                    (execution_id,),
                )
                return cur.rowcount > 0
        except Exception as exc:
            logger.warning("Could not delete execution %s: %s", execution_id, exc)
            return False

    def clear_executions(self, workflow_id: str | None = None) -> int:
        """Delete execution history records (all, or filtered by workflow_id)."""
        try:
            with connect_chat_db() as conn:
                if workflow_id:
                    cur = conn.execute(
                        "DELETE FROM workflow_executions WHERE workflow_id = ?",
                        (workflow_id,),
                    )
                else:
                    cur = conn.execute("DELETE FROM workflow_executions")
                return int(cur.rowcount or 0)
        except Exception as exc:
            logger.warning("Could not clear executions: %s", exc)
            return 0

    def _record_schedule_slot(self, workflow_id: str, slot: str) -> None:
        self._last_schedule_slots[workflow_id] = slot
        try:
            with connect_chat_db() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO workflow_schedule_runs (workflow_id, last_slot, last_triggered_at)
                    VALUES (?, ?, ?)
                    """,
                    (workflow_id, slot, time.time()),
                )
        except Exception as exc:
            logger.warning("Could not persist schedule slot for %s: %s", workflow_id, exc)

    def run_due_scheduled_workflows(
        self,
        now: datetime | None = None,
        *,
        async_exec: bool = False,
    ) -> list[WorkflowExecutionRecord]:
        """Trigger all enabled scheduled workflows whose cron matches the current minute slot."""
        if now is None:
            tz, _ = resolve_scheduler_timezone()
            now_local = datetime.now(tz)
        else:
            now_local = now
        slot = now_local.strftime("%Y-%m-%dT%H:%M")

        due: list[tuple[str, str]] = []
        with self._schedule_lock:
            for wf in list(self._definitions.values()):
                if not wf.enabled:
                    continue
                if (wf.trigger_type or "").strip().lower() != "scheduled":
                    continue
                sched = (wf.schedule or "").strip()
                if not sched or not cron_matches(sched, now_local):
                    continue
                if self._last_schedule_slots.get(wf.id) == slot or wf.id in self._active_scheduled_runs:
                    continue
                self._record_schedule_slot(wf.id, slot)
                self._active_scheduled_runs.add(wf.id)
                due.append((wf.id, sched))

        def _run_one(wf_id: str, sched: str) -> WorkflowExecutionRecord | None:
            try:
                logger.info("Running scheduled workflow '%s' (schedule=%r, slot=%s)", wf_id, sched, slot)
                return self.start_execution(
                    wf_id,
                    inputs={"_trigger": "scheduled", "_schedule": sched, "_scheduled_slot": slot},
                )
            except Exception as exc:
                logger.error("Scheduled workflow '%s' failed: %s", wf_id, exc)
                return None
            finally:
                with self._schedule_lock:
                    self._active_scheduled_runs.discard(wf_id)

        if async_exec:
            for wf_id, sched in due:
                threading.Thread(
                    target=_run_one,
                    args=(wf_id, sched),
                    name=f"workflow-cron-{wf_id}",
                    daemon=True,
                ).start()
            return []

        records: list[WorkflowExecutionRecord] = []
        for wf_id, sched in due:
            rec = _run_one(wf_id, sched)
            if rec is not None:
                records.append(rec)
        return records

    def start_scheduler(self, poll_interval_seconds: float = 20.0) -> bool:
        """Start the background cron scheduler thread if not already running."""
        with self._schedule_lock:
            if self._scheduler_thread is not None and self._scheduler_thread.is_alive():
                return False
            self._scheduler_stop_event.clear()

            def _loop() -> None:
                tz, tz_label = resolve_scheduler_timezone()
                logger.info("Workflow cron scheduler started (timezone=%s, now=%s)", tz_label, datetime.now(tz).isoformat())
                while not self._scheduler_stop_event.is_set():
                    try:
                        self.run_due_scheduled_workflows(async_exec=True)
                    except Exception as exc:
                        logger.warning("Workflow scheduler poll error: %s", exc)
                    self._scheduler_stop_event.wait(poll_interval_seconds)

            self._scheduler_thread = threading.Thread(
                target=_loop,
                name="workflow-cron-scheduler",
                daemon=True,
            )
            self._scheduler_thread.start()
            return True

    def stop_scheduler(self) -> None:
        """Signal the background workflow cron scheduler thread to stop."""
        self._scheduler_stop_event.set()
        thread = self._scheduler_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def get_scheduler_status(self) -> dict[str, Any]:
        """Return current scheduler thread status, resolved timezone, and scheduled workflows."""
        tz, tz_label = resolve_scheduler_timezone()
        now_local = datetime.now(tz)
        with self._schedule_lock:
            slots = dict(self._last_schedule_slots)
            running = self._scheduler_thread is not None and self._scheduler_thread.is_alive()
        scheduled = [
            {
                "id": wf.id,
                "name": wf.name,
                "schedule": wf.schedule,
                "enabled": wf.enabled,
                "last_slot": slots.get(wf.id),
            }
            for wf in self._definitions.values()
            if (wf.trigger_type or "").strip().lower() == "scheduled"
        ]
        return {
            "running": running,
            "timezone": tz_label,
            "current_local_time": now_local.isoformat(),
            "scheduled_workflows": scheduled,
        }


# Global singleton instance
workflow_engine = WorkflowEngine()
