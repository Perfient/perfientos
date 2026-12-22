"""
Unit and integration tests for PerfientOS Workflow Orchestrator and API.
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient

# Ensure src/ is on sys.path
SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import server
import core.config as _core_config  # noqa: F401
from workflows.engine import WorkflowEngine
from workflows.models import (
    ExecutionStatus,
    StepType,
    WorkflowDefinition,
    WorkflowStep,
)


class TestWorkflowEngine(unittest.TestCase):
    def setUp(self):
        self.engine = WorkflowEngine()
        self.client = TestClient(server.app)

    def test_builtin_workflows_registered(self):
        """Verify built-in enterprise workflow templates are registered."""
        workflows = self.engine.list_workflows()
        self.assertGreaterEqual(len(workflows), 1)
        wf_ids = {w.id for w in workflows}
        self.assertIn("doc-ingest-summary", wf_ids)

    def test_workflow_lifecycle_with_approval(self):
        """Test workflow execution, pause at approval checkpoint, and resume upon approval."""
        wf = WorkflowDefinition(
            id="test-approval-pipeline",
            name="Test Approval Pipeline",
            initial_step="step_tool",
            steps=[
                WorkflowStep(
                    id="step_tool",
                    name="Step 1: Tool Execution",
                    type=StepType.TOOL,
                    config={"tool": "list_files"},
                    next_step="step_checkpoint",
                ),
                WorkflowStep(
                    id="step_checkpoint",
                    name="Step 2: Human Approval",
                    type=StepType.APPROVAL,
                    config={"prompt": "Approve publication?"},
                    next_step="step_final",
                ),
                WorkflowStep(
                    id="step_final",
                    name="Step 3: Completion",
                    type=StepType.TOOL,
                    config={"tool": "notify"},
                    next_step=None,
                ),
            ],
        )
        self.engine.register_workflow(wf)

        # 1. Start execution
        record = self.engine.start_execution(wf.id, inputs={"project": "Enterprise Alpha"})
        self.assertEqual(record.status, ExecutionStatus.WAITING_APPROVAL)
        self.assertEqual(record.requires_approval_step, "step_checkpoint")
        self.assertIn("step_tool", record.step_results)
        self.assertEqual(record.step_results["step_tool"].status, ExecutionStatus.COMPLETED)

        # 2. Approve checkpoint
        resumed = self.engine.approve_step(
            execution_id=record.execution_id,
            step_id="step_checkpoint",
            approved=True,
            comments="Verified safe by compliance officer",
        )
        self.assertEqual(resumed.status, ExecutionStatus.COMPLETED)
        self.assertIn("step_final", resumed.step_results)
        self.assertEqual(resumed.step_results["step_final"].status, ExecutionStatus.COMPLETED)

    def test_workflow_rejection(self):
        """Verify rejecting an approval step cancels execution and marks error."""
        wf = WorkflowDefinition(
            id="test-rejection-pipeline",
            name="Test Rejection Pipeline",
            initial_step="checkpoint",
            steps=[
                WorkflowStep(
                    id="checkpoint",
                    name="Approval Required",
                    type=StepType.APPROVAL,
                    config={"prompt": "Approve?"},
                    next_step=None,
                ),
            ],
        )
        self.engine.register_workflow(wf)
        record = self.engine.start_execution(wf.id, inputs={})
        self.assertEqual(record.status, ExecutionStatus.WAITING_APPROVAL)

        rejected = self.engine.approve_step(
            execution_id=record.execution_id,
            step_id="checkpoint",
            approved=False,
            comments="Unauthorized request",
        )
        self.assertEqual(rejected.status, ExecutionStatus.CANCELLED)
        self.assertIn("Unauthorized request", rejected.error)

    def test_workflow_api_endpoints(self):
        """Verify REST API endpoints for workflow discovery and execution."""
        # GET /api/workflows
        res = self.client.get("/api/workflows")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("workflows", data)
        self.assertTrue(any(w["id"] == "doc-ingest-summary" for w in data["workflows"]))

        # POST /api/workflows/doc-ingest-summary/run
        run_res = self.client.post("/api/workflows/doc-ingest-summary/run", json={"inputs": {"file_path": "/data/test.pdf"}})
        self.assertEqual(run_res.status_code, 200)
        run_data = run_res.json()
        self.assertTrue(run_data["ok"])
        exec_id = run_data["execution"]["execution_id"]

        # GET /api/workflows/executions/{execution_id}
        status_res = self.client.get(f"/api/workflows/executions/{exec_id}")
        self.assertEqual(status_res.status_code, 200)
        status_data = status_res.json()
        self.assertEqual(status_data["execution_id"], exec_id)

    def test_workflow_spec_doc_endpoint(self):
        """Verify workflow spec documentation endpoint returns markdown and supports download."""
        res = self.client.get("/api/workflows/docs/spec")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("markdown", data)
        self.assertIn("PerfientOS Workflow Specification", data["markdown"])

        dl_res = self.client.get("/api/workflows/docs/spec?download=true")
        self.assertEqual(dl_res.status_code, 200)
        self.assertIn("text/markdown", dl_res.headers.get("content-type", ""))

    def _setup_isolated_comm_hub_env(self, temp_dir: Path):
        """Provision isolated Communication Hub SQLite DB, DATA_DIR, and DOC_INDEX_DB."""
        from core.apps.manager import app_manager

        mod = app_manager.get_app_module("communication-hub")
        self.assertIsNotNone(mod)

        db_file = temp_dir / "comm_hub_wf_test.sqlite3"

        def _test_conn(name: str | None = None) -> sqlite3.Connection:
            conn = sqlite3.connect(str(db_file), timeout=20)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.row_factory = sqlite3.Row
            return conn

        data_root = temp_dir / "data"
        data_root.mkdir(parents=True, exist_ok=True)
        doc_db = data_root / ".perfient" / "docs.sqlite3"

        return mod, _test_conn, data_root, doc_db

    def test_comm_hub_intelligence_workflow_registered(self):
        """Verify comm-hub-intelligence workflow is auto-discovered from Communication Hub."""
        workflows = self.engine.list_workflows()
        wf_map = {w.id: w for w in workflows}
        self.assertIn("comm-hub-intelligence", wf_map)

        wf = wf_map["comm-hub-intelligence"]
        step_ids = [s.id for s in wf.steps]
        self.assertEqual(
            step_ids,
            [
                "sync_email_accounts",
                "sync_whatsapp_accounts",
                "read_emails",
                "read_whatsapp_messages",
                "analyze_communications",
                "build_knowledge_base",
            ],
        )
        self.assertEqual(wf.output_destination.get("path"), "/data/Documents/Communication_Hub_KB")

        res = self.client.get("/api/workflows")
        self.assertEqual(res.status_code, 200)
        self.assertTrue(any(w["id"] == "comm-hub-intelligence" for w in res.json()["workflows"]))

    def test_comm_hub_intelligence_end_to_end_execution(self):
        """Run comm-hub-intelligence end-to-end with mocked IMAP, WhatsApp, and LLM."""
        temp_dir = Path(tempfile.mkdtemp(prefix="perfient_comm_wf_"))
        try:
            mod, _test_conn, data_root, doc_db = self._setup_isolated_comm_hub_env(temp_dir)

            with (
                patch.object(mod.sdk.database, "get_connection", _test_conn),
                patch.object(server, "DATA_DIR", str(data_root)),
                patch.object(server, "DOC_INDEX_DB", str(doc_db)),
            ):
                server._init_doc_db()
                mod._init_db()

                now = time.time()
                with mod._get_db() as conn:
                    conn.execute(
                        "UPDATE email_accounts SET label = ?, sender_email = ?, imap_hostname = ?, imap_username = ?, imap_password = ? WHERE id = 'default'",
                        ("Work Mail", "ops@perfient.local", "imap.perfient.local", "ops@perfient.local", "secret"),
                    )
                    conn.execute(
                        """INSERT INTO whatsapp_accounts
                           (id, label, mode, is_default, enabled, phone_number, api_base_url, session_name, created_at, updated_at)
                           VALUES (?, ?, 'waha', 1, 1, ?, 'http://perfient_whatsapp_bridge:3000', 'default', ?, ?)""",
                        ("wa-ops", "Ops WhatsApp", "15550001111", now, now),
                    )

                mock_emails = [
                    {
                        "id": "em_q4_budget",
                        "account_id": "default",
                        "sender": "cfo@perfient.local",
                        "recipient": "ops@perfient.local",
                        "subject": "Q4 Cloud Budget & Contract Renewal",
                        "date_str": "Thu, 10 Dec 2026 09:00:00 +0000",
                        "received_at": now - 120,
                        "body_text": "Please review and approve the Q4 cloud budget spreadsheet by Friday 2026-12-18. Our AWS enterprise discount renewal expires on 2026-12-20.",
                        "body_html": "",
                    }
                ]

                def _fake_waha_get(url, **kwargs):
                    resp = MagicMock()
                    resp.status_code = 200
                    resp.text = "[]"
                    if url.endswith("/chats"):
                        resp.json.return_value = [{"id": "15559998888@c.us"}]
                    else:
                        resp.json.return_value = [
                            {
                                "id": "wamid_101",
                                "fromMe": False,
                                "from": "15559998888@c.us",
                                "pushName": "Alice Partner",
                                "body": "Reminder: Partner sync meeting tomorrow at 10:30 AM. Please send the signed SLA PDF.",
                                "timestamp": now - 60,
                            }
                        ]
                    return resp

                mock_httpx_client = MagicMock()
                mock_httpx_client.__enter__.return_value = mock_httpx_client
                mock_httpx_client.__exit__.return_value = False
                mock_httpx_client.get.side_effect = _fake_waha_get

                captured_prompts: list[str] = []

                class _FakeProvider:
                    def complete(self, messages, **kwargs):
                        captured_prompts.append(messages[0]["content"])
                        return json.dumps(
                            {
                                "summary": "Q4 cloud budget approval and partner SLA signature require attention across Email and WhatsApp.",
                                "action_items": [
                                    {
                                        "title": "Approve Q4 cloud budget spreadsheet",
                                        "owner": "Ops Team",
                                        "priority": "high",
                                        "due_date": "2026-12-18",
                                        "source_channel": "email",
                                        "source_ref": "Work Mail: Q4 Cloud Budget & Contract Renewal",
                                        "details": "Requested by CFO",
                                    },
                                    {
                                        "title": "Send signed SLA PDF to Alice Partner",
                                        "owner": "Ops Team",
                                        "priority": "medium",
                                        "due_date": "2026-12-11",
                                        "source_channel": "whatsapp",
                                        "source_ref": "Ops WhatsApp: Alice Partner",
                                        "details": "Follow up on WhatsApp thread",
                                    },
                                ],
                                "reminders": [
                                    {
                                        "title": "AWS enterprise discount renewal expires",
                                        "remind_at": "2026-12-20",
                                        "source_channel": "email",
                                        "source_ref": "Work Mail: Q4 Cloud Budget & Contract Renewal",
                                        "notes": "Confirm renewal terms before expiry",
                                    },
                                    {
                                        "title": "Partner sync meeting with Alice Partner",
                                        "remind_at": "Tomorrow 10:30 AM",
                                        "source_channel": "whatsapp",
                                        "source_ref": "Ops WhatsApp: Alice Partner",
                                        "notes": "Bring signed SLA",
                                    },
                                ],
                                "knowledge_base": [
                                    {
                                        "title": "AWS Enterprise Discount Renewal Policy",
                                        "category": "Vendor Contracts",
                                        "tags": ["aws", "renewal", "budget"],
                                        "summary": "AWS enterprise discount renewal is scheduled for 2026-12-20 alongside Q4 cloud budget sign-off.",
                                        "facts": [
                                            "Q4 cloud budget deadline is 2026-12-18.",
                                            "AWS enterprise discount expires 2026-12-20.",
                                        ],
                                        "source_channel": "email",
                                        "source_ref": "Work Mail: cfo@perfient.local",
                                    }
                                ],
                            }
                        )

                with (
                    patch.object(mod.EmailReceiver, "fetch_recent_emails", return_value=(True, mock_emails, "Fetched 1 email.")),
                    patch.object(mod.httpx, "Client", return_value=mock_httpx_client),
                    patch("ai.router.model_router.resolve_model", return_value=(_FakeProvider(), "mock-local")),
                ):
                    run_res = self.client.post("/api/workflows/comm-hub-intelligence/run", json={"inputs": {}})
                    self.assertEqual(run_res.status_code, 200)
                    payload = run_res.json()
                    self.assertTrue(payload["ok"])

                    execution = payload["execution"]
                    self.assertEqual(execution["status"], "completed")

                    # Verify syncs ran and email body was read without mutating is_read
                    self.assertEqual(execution["step_results"]["sync_email_accounts"]["output"]["new_count"], 1)
                    self.assertEqual(execution["step_results"]["sync_whatsapp_accounts"]["output"]["new_count"], 1)
                    read_emails_out = execution["step_results"]["read_emails"]["output"]
                    self.assertEqual(len(read_emails_out["emails"]), 1)
                    self.assertIn("AWS enterprise discount renewal", read_emails_out["emails"][0]["body_text"])
                    self.assertEqual(read_emails_out["emails"][0]["is_read"], 0)

                    with mod._get_db() as conn:
                        row = conn.execute("SELECT is_read FROM received_emails WHERE id = 'em_q4_budget'").fetchone()
                        self.assertEqual(row["is_read"], 0)

                    # Verify prompt received synced emails and WhatsApp messages
                    self.assertEqual(len(captured_prompts), 1)
                    self.assertIn("Q4 Cloud Budget & Contract Renewal", captured_prompts[0])
                    self.assertIn("Partner sync meeting tomorrow at 10:30 AM", captured_prompts[0])

                    # Verify Knowledge Base artifacts on disk
                    kb_dir = data_root / "Documents" / "Communication_Hub_KB"
                    self.assertTrue((kb_dir / "LATEST_DIGEST.md").is_file())
                    self.assertTrue((kb_dir / "ACTION_ITEMS.md").is_file())
                    self.assertTrue((kb_dir / "action_items.json").is_file())
                    self.assertTrue((kb_dir / "REMINDERS.md").is_file())
                    self.assertTrue((kb_dir / "reminders.json").is_file())
                    self.assertTrue((kb_dir / "KNOWLEDGE_BASE_INDEX.md").is_file())
                    self.assertTrue(any((kb_dir / "digests").glob("digest-*.md")))
                    self.assertTrue((kb_dir / "knowledge" / "aws-enterprise-discount-renewal-policy.md").is_file())

                    # Verify RAG / FTS5 indexing via server.tool_search_documents
                    search_res = server.tool_search_documents("AWS enterprise discount renewal")
                    self.assertGreaterEqual(search_res["count"], 1)

                    # Verify Knowledge Base inspection API endpoint
                    kb_api_res = self.client.get("/api/workflows/communication-hub/knowledge-base")
                    self.assertEqual(kb_api_res.status_code, 200)
                    kb_snapshot = kb_api_res.json()
                    self.assertTrue(kb_snapshot["exists"])
                    self.assertEqual(len(kb_snapshot["action_items"]), 2)
                    self.assertEqual(len(kb_snapshot["reminders"]), 2)
                    self.assertEqual(len(kb_snapshot["knowledge_base_files"]), 1)
                    self.assertIn("Q4 cloud budget approval", kb_snapshot["latest_digest"])

                    # Verify automatic Chat creation with daily Communication Hub digest & saved files
                    chat_id = execution.get("chat_id")
                    self.assertTrue(chat_id)
                    chat_res = self.client.get(f"/api/chats/{chat_id}")
                    self.assertEqual(chat_res.status_code, 200)
                    chat_data = chat_res.json()
                    self.assertIn("Communication Hub Digest & Knowledge Base", chat_data["title"])
                    self.assertGreaterEqual(len(chat_data["messages"]), 2)
                    assistant_msg = chat_data["messages"][-1]["content"]
                    self.assertIn("Q4 cloud budget approval", assistant_msg)
                    self.assertIn("Approve Q4 cloud budget spreadsheet", assistant_msg)
                    self.assertIn("AWS enterprise discount renewal expires", assistant_msg)
                    self.assertIn("Documents/Communication_Hub_KB", assistant_msg)
                    self.client.delete(f"/api/chats/{chat_id}")
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_comm_hub_intelligence_partial_channel_and_offline_llm_fallback(self):
        """Verify graceful completion when WhatsApp is unconfigured and local LLM is offline."""
        temp_dir = Path(tempfile.mkdtemp(prefix="perfient_comm_fallback_"))
        try:
            mod, _test_conn, data_root, doc_db = self._setup_isolated_comm_hub_env(temp_dir)

            with (
                patch.object(mod.sdk.database, "get_connection", _test_conn),
                patch.object(server, "DATA_DIR", str(data_root)),
                patch.object(server, "DOC_INDEX_DB", str(doc_db)),
            ):
                server._init_doc_db()
                mod._init_db()

                now = time.time()
                mock_emails = [
                    {
                        "id": "em_fallback_1",
                        "account_id": "default",
                        "sender": "security@perfient.local",
                        "recipient": "admin@perfient.local",
                        "subject": "Urgent: Rotate TLS Certificates",
                        "date_str": "Thu, 10 Dec 2026 08:00:00 +0000",
                        "received_at": now - 30,
                        "body_text": "Urgent: Please rotate the gateway TLS certificates before deadline 2026-12-15. Reminder: Security review meeting on Monday at 09:00 AM.",
                        "body_html": "",
                    }
                ]

                with (
                    patch.object(mod.EmailReceiver, "fetch_recent_emails", return_value=(True, mock_emails, "Fetched 1 email.")),
                    patch("ai.router.model_router.resolve_model", side_effect=RuntimeError("Local LLM offline")),
                ):
                    record = self.engine.start_execution("comm-hub-intelligence", inputs={})
                    self.assertEqual(record.status, ExecutionStatus.COMPLETED)

                    # WhatsApp sync had no configured account -> recorded as non-fatal warning
                    self.assertEqual(record.step_results["sync_whatsapp_accounts"].output["status"], "warning")

                    # Deterministic fallback extracted summary, action items, reminders, and KB
                    analysis = record.step_results["analyze_communications"].output
                    self.assertEqual(analysis["analysis_mode"], "deterministic_fallback")
                    self.assertGreaterEqual(len(analysis["action_items"]), 1)
                    self.assertGreaterEqual(len(analysis["reminders"]), 1)
                    self.assertGreaterEqual(len(analysis["knowledge_base"]), 1)

                    kb_out = record.step_results["build_knowledge_base"].output
                    self.assertEqual(kb_out["counts"]["emails_read"], 1)
                    self.assertGreaterEqual(kb_out["counts"]["indexed_documents"], 4)
                    self.assertTrue((data_root / "Documents" / "Communication_Hub_KB" / "LATEST_DIGEST.md").is_file())
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_cron_matcher_and_scheduled_workflow_execution_at_8am(self):
        """Verify cron matcher, scheduled workflow execution at 08:00 AM without double-triggering, and status API."""
        from datetime import datetime, timezone
        from workflows.engine import cron_matches

        dt_8am = datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc)  # Friday (weekday=4, cron dow=5)
        self.assertTrue(cron_matches("0 8 * * *", dt_8am))
        self.assertFalse(cron_matches("0 8 * * *", datetime(2026, 12, 11, 7, 59, tzinfo=timezone.utc)))
        self.assertFalse(cron_matches("0 8 * * *", datetime(2026, 12, 11, 8, 1, tzinfo=timezone.utc)))
        self.assertFalse(cron_matches("0 8 * * *", datetime(2026, 12, 11, 9, 0, tzinfo=timezone.utc)))
        self.assertTrue(cron_matches("0 9 * * 1-5", datetime(2026, 12, 11, 9, 0, tzinfo=timezone.utc)))
        self.assertFalse(cron_matches("0 9 * * 1-5", datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)))
        self.assertTrue(cron_matches("0 8 * * 0", datetime(2026, 12, 13, 8, 0, tzinfo=timezone.utc)))
        self.assertTrue(cron_matches("0 8 * * 7", datetime(2026, 12, 13, 8, 0, tzinfo=timezone.utc)))
        self.assertTrue(cron_matches("*/15 * * * *", datetime(2026, 12, 11, 8, 15, tzinfo=timezone.utc)))
        self.assertTrue(cron_matches("@daily", datetime(2026, 12, 11, 0, 0, tzinfo=timezone.utc)))

        comm_wf = self.engine.get_workflow("comm-hub-intelligence")
        self.assertIsNotNone(comm_wf)
        self.assertEqual(comm_wf.trigger_type, "scheduled")
        self.assertEqual(comm_wf.schedule, "0 8 * * *")

        temp_dir = Path(tempfile.mkdtemp(prefix="perfient_sched_wf_"))
        try:
            db_file = temp_dir / "sched_test.sqlite3"

            def _isolated_conn() -> sqlite3.Connection:
                conn = sqlite3.connect(str(db_file), timeout=20)
                conn.row_factory = sqlite3.Row
                return conn

            with patch("workflows.engine.connect_chat_db", _isolated_conn):
                iso_engine = WorkflowEngine()
                # Disable comm-hub-intelligence inside isolated engine so only our lightweight 8AM workflow runs
                if "comm-hub-intelligence" in iso_engine._definitions:
                    iso_engine._definitions["comm-hub-intelligence"].enabled = False
                sched_wf = WorkflowDefinition(
                    id="daily-8am-smoke",
                    name="Daily 8AM Smoke",
                    trigger_type="scheduled",
                    schedule="0 8 * * *",
                    initial_step="step_one",
                    steps=[
                        WorkflowStep(
                            id="step_one",
                            name="Run Tool",
                            type=StepType.TOOL,
                            config={"tool": "list_files"},
                            next_step=None,
                        )
                    ],
                )
                iso_engine.register_workflow(sched_wf)

                triggered = iso_engine.run_due_scheduled_workflows(now=dt_8am, async_exec=False)
                self.assertEqual(len(triggered), 1)
                self.assertEqual(triggered[0].workflow_id, "daily-8am-smoke")
                self.assertEqual(triggered[0].status, ExecutionStatus.COMPLETED)
                self.assertEqual(triggered[0].inputs.get("_trigger"), "scheduled")

                # Same minute slot must not double-trigger
                second_pass = iso_engine.run_due_scheduled_workflows(now=dt_8am, async_exec=False)
                self.assertEqual(second_pass, [])
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

        status_res = self.client.get("/api/workflows/scheduler/status")
        self.assertEqual(status_res.status_code, 200)
        status_payload = status_res.json()
        self.assertIn("timezone", status_payload)
        self.assertIn("scheduled_workflows", status_payload)
        self.assertTrue(any(w["id"] == "comm-hub-intelligence" for w in status_payload["scheduled_workflows"]))

    def test_delete_workflow_tombstone_and_delete_executions_api(self):
        """Verify tombstones prevent bundled workflow resurrection and execution delete/clear APIs & UI."""
        temp_dir = Path(tempfile.mkdtemp(prefix="perfient_del_wf_"))
        try:
            db_file = temp_dir / "del_test.sqlite3"

            def _isolated_conn() -> sqlite3.Connection:
                conn = sqlite3.connect(str(db_file), timeout=20)
                conn.row_factory = sqlite3.Row
                return conn

            with patch("workflows.engine.connect_chat_db", _isolated_conn):
                iso_engine = WorkflowEngine()
                self.assertIsNotNone(iso_engine.get_workflow("doc-ingest-summary"))
                self.assertTrue(iso_engine.delete_workflow("doc-ingest-summary"))
                self.assertIsNone(iso_engine.get_workflow("doc-ingest-summary"))

                # Reloading app workflows and re-instantiating engine must NOT resurrect deleted workflow
                iso_engine.reload_app_workflows()
                self.assertIsNone(iso_engine.get_workflow("doc-ingest-summary"))
                iso_engine2 = WorkflowEngine()
                self.assertIsNone(iso_engine2.get_workflow("doc-ingest-summary"))

                # Re-registering clears tombstone
                re_wf = WorkflowDefinition(
                    id="doc-ingest-summary",
                    name="Restored Doc Workflow",
                    steps=[],
                )
                iso_engine2.register_workflow(re_wf)
                self.assertIsNotNone(iso_engine2.get_workflow("doc-ingest-summary"))
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

        # Exercise execution deletion + workflow deletion over REST API using a temporary workflow ID
        temp_wf_id = f"temp-del-wf-{int(time.time() * 1000)}"
        wf_payload = {
            "id": temp_wf_id,
            "name": "Temp Delete Test Workflow",
            "trigger_type": "manual",
            "initial_step": "noop",
            "steps": [
                {
                    "id": "noop",
                    "name": "Noop Tool",
                    "type": "tool",
                    "config": {"tool": "list_files"},
                    "next_step": None,
                }
            ],
        }
        try:
            create_res = self.client.post("/api/workflows", json=wf_payload)
            self.assertEqual(create_res.status_code, 200)

            run1 = self.client.post(f"/api/workflows/{temp_wf_id}/run", json={"inputs": {}}).json()["execution"]
            exec_id_1 = run1["execution_id"]

            del_exec_res = self.client.delete(f"/api/workflows/executions/{exec_id_1}")
            self.assertEqual(del_exec_res.status_code, 200)
            self.assertEqual(del_exec_res.json().get("deleted"), exec_id_1)
            self.assertEqual(self.client.get(f"/api/workflows/executions/{exec_id_1}").status_code, 404)

            self.client.post(f"/api/workflows/{temp_wf_id}/run", json={"inputs": {}})
            self.client.post(f"/api/workflows/{temp_wf_id}/run", json={"inputs": {}})
            clear_res = self.client.delete(f"/api/workflows/executions?workflow_id={temp_wf_id}")
            self.assertEqual(clear_res.status_code, 200)
            self.assertGreaterEqual(clear_res.json().get("deleted_count", 0), 2)
        finally:
            del_wf_res = self.client.delete(f"/api/workflows/{temp_wf_id}")
            self.assertEqual(del_wf_res.status_code, 200)
            self.assertEqual(self.client.delete(f"/api/workflows/{temp_wf_id}").status_code, 404)

        # Frontend delete & App Hub load UI assertions
        repo_root = Path(__file__).resolve().parent.parent
        workflows_js = (repo_root / "frontend" / "js" / "workflows.js").read_text(encoding="utf-8")
        hub_js = (repo_root / "frontend" / "js" / "hub.js").read_text(encoding="utf-8")
        index_html = (repo_root / "frontend" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("const isCustom =", workflows_js)
        self.assertIn("secondary-btn delete-wf-btn", workflows_js)
        self.assertIn("cache: 'no-store'", workflows_js)
        self.assertIn("wf-retry-load-btn", workflows_js)
        self.assertIn("delete-exec-btn", workflows_js)
        self.assertIn("/api/workflows/executions/", workflows_js)
        self.assertIn("else if (tabName === 'workflows')", hub_js)
        self.assertIn("window.loadHubWorkflows", hub_js)
        self.assertIn("hub-workflows-refresh-btn", index_html)
        self.assertIn("workflows-clear-executions-btn", index_html)
        self.assertIn("hub.js?v=2.14.2-workflow-save-fix", index_html)
        self.assertIn("workflows.js?v=2.9.7-workflow-inputs", index_html)

    def test_every_workflow_creates_chat_with_outcome_and_daily_comm_hub_chat(self):
        """Every manual, scheduled, and failed workflow appends to a single persistent UUID Chat per workflow."""
        import uuid
        from datetime import datetime, timezone
        from workflows.models import WorkflowExecutionRecord

        temp_dir = Path(tempfile.mkdtemp(prefix="perfient_wf_chats_"))
        try:
            db_file = temp_dir / "wf_chats_test.sqlite3"

            def _isolated_conn() -> sqlite3.Connection:
                conn = sqlite3.connect(str(db_file), timeout=20)
                conn.row_factory = sqlite3.Row
                return conn

            with (
                patch("workflows.engine.connect_chat_db", _isolated_conn),
                patch.object(server, "_connect_chat_db", _isolated_conn),
            ):
                iso_engine = WorkflowEngine()
                if "comm-hub-intelligence" in iso_engine._definitions:
                    iso_engine._definitions["comm-hub-intelligence"].enabled = False

                # 1. Generic manual workflow creates a persistent chat and appends subsequent runs
                custom_wf = WorkflowDefinition(
                    id="custom-summary-chat-wf",
                    name="Custom Summary Workflow",
                    trigger_type="manual",
                    initial_step="step_run",
                    steps=[
                        WorkflowStep(
                            id="step_run",
                            name="Generate Summary",
                            type=StepType.TOOL,
                            config={"tool": "list_files"},
                            next_step=None,
                        )
                    ],
                )
                iso_engine.register_workflow(custom_wf)
                rec_manual = iso_engine.start_execution(custom_wf.id, inputs={"topic": "Q4 Review"})
                self.assertEqual(rec_manual.status, ExecutionStatus.COMPLETED)
                self.assertIsNotNone(rec_manual.chat_id)
                uuid.UUID(rec_manual.chat_id)
                self.assertEqual(rec_manual.outputs.get("_chat_id"), rec_manual.chat_id)

                execs = iso_engine.list_executions(limit=20)
                matching = [e for e in execs if e["execution_id"] == rec_manual.execution_id]
                self.assertEqual(len(matching), 1)
                self.assertEqual(matching[0]["chat_id"], rec_manual.chat_id)

                chat_res = self.client.get(f"/api/chats/{rec_manual.chat_id}")
                self.assertEqual(chat_res.status_code, 200)
                chat_payload = chat_res.json()
                self.assertEqual(chat_payload["title"], "⚡ Custom Summary Workflow")
                self.assertEqual(len(chat_payload["messages"]), 2)
                self.assertIn("Q4 Review", chat_payload["messages"][0]["content"])
                self.assertIn("Executed list_files successfully", chat_payload["messages"][1]["content"])

                # Run #2 appends to the exact same chat_id (4 messages total, 1 chat)
                rec_manual_2 = iso_engine.start_execution(custom_wf.id, inputs={"topic": "Q1 Plan"})
                self.assertEqual(rec_manual_2.status, ExecutionStatus.COMPLETED)
                self.assertEqual(rec_manual_2.chat_id, rec_manual.chat_id)
                chat_payload_2 = self.client.get(f"/api/chats/{rec_manual.chat_id}").json()
                self.assertEqual(len(chat_payload_2["messages"]), 4)
                self.assertIn("Q4 Review", chat_payload_2["messages"][0]["content"])
                self.assertIn("Q1 Plan", chat_payload_2["messages"][2]["content"])
                custom_chats = [
                    c for c in self.client.get("/api/chats").json()["chats"]
                    if "Custom Summary Workflow" in c["title"]
                ]
                self.assertEqual(len(custom_chats), 1)

                # Run #3 still appends to the same chat even after clearing execution history
                iso_engine.clear_executions(custom_wf.id)
                rec_manual_3 = iso_engine.start_execution(custom_wf.id, inputs={"topic": "Q2 Forecast"})
                self.assertEqual(rec_manual_3.chat_id, rec_manual.chat_id)
                chat_payload_3 = self.client.get(f"/api/chats/{rec_manual.chat_id}").json()
                self.assertEqual(len(chat_payload_3["messages"]), 6)
                self.assertIn("Q2 Forecast", chat_payload_3["messages"][4]["content"])

                # Deleting the chat and running #4 creates a clean fresh chat (2 messages)
                with _isolated_conn() as conn:
                    conn.execute("DELETE FROM chats WHERE id = ?", (rec_manual.chat_id,))
                rec_manual_4 = iso_engine.start_execution(custom_wf.id, inputs={"topic": "Fresh Start"})
                self.assertEqual(rec_manual_4.status, ExecutionStatus.COMPLETED)
                self.assertIsNotNone(rec_manual_4.chat_id)
                chat_payload_4 = self.client.get(f"/api/chats/{rec_manual_4.chat_id}").json()
                self.assertEqual(len(chat_payload_4["messages"]), 2)
                self.assertIn("Fresh Start", chat_payload_4["messages"][0]["content"])

                # 2. Scheduled workflow at 08:00 across Day 1 and Day 2 appends to the same chat
                sched_wf = WorkflowDefinition(
                    id="daily-8am-chat-wf",
                    name="Daily 8AM Report",
                    trigger_type="scheduled",
                    schedule="0 8 * * *",
                    initial_step="step_one",
                    steps=[
                        WorkflowStep(
                            id="step_one",
                            name="Collect Daily Status",
                            type=StepType.TOOL,
                            config={"tool": "list_files"},
                            next_step=None,
                        )
                    ],
                )
                iso_engine.register_workflow(sched_wf)
                dt_8am_day1 = datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc)
                triggered_day1 = iso_engine.run_due_scheduled_workflows(now=dt_8am_day1, async_exec=False)
                self.assertEqual(len(triggered_day1), 1)
                sched_rec_1 = triggered_day1[0]
                self.assertIsNotNone(sched_rec_1.chat_id)
                uuid.UUID(sched_rec_1.chat_id)

                dt_8am_day2 = datetime(2026, 12, 12, 8, 0, tzinfo=timezone.utc)
                triggered_day2 = iso_engine.run_due_scheduled_workflows(now=dt_8am_day2, async_exec=False)
                self.assertEqual(len(triggered_day2), 1)
                sched_rec_2 = triggered_day2[0]
                self.assertEqual(sched_rec_2.chat_id, sched_rec_1.chat_id)

                sched_chat_res = self.client.get(f"/api/chats/{sched_rec_1.chat_id}")
                self.assertEqual(sched_chat_res.status_code, 200)
                sched_chat = sched_chat_res.json()
                self.assertEqual(sched_chat["title"], "⚡ Daily 8AM Report")
                self.assertEqual(len(sched_chat["messages"]), 4)
                self.assertIn("Scheduled (`0 8 * * *`)", sched_chat["messages"][1]["content"])
                self.assertIn("Scheduled (`0 8 * * *`)", sched_chat["messages"][3]["content"])
                list_chats_res = self.client.get("/api/chats")
                self.assertEqual(list_chats_res.status_code, 200)
                daily_chats = [c for c in list_chats_res.json()["chats"] if c["id"] == sched_rec_1.chat_id]
                self.assertEqual(len(daily_chats), 1)

                # 2b. Legacy pre-existing random-UUID workflow chat is migrated & appended seamlessly
                legacy_wf = WorkflowDefinition(
                    id="legacy-migration-wf",
                    name="Legacy Migration Workflow",
                    trigger_type="manual",
                    initial_step="step_one",
                    steps=[
                        WorkflowStep(
                            id="step_one",
                            name="Legacy Step",
                            type=StepType.TOOL,
                            config={"tool": "list_files"},
                            next_step=None,
                        )
                    ],
                )
                iso_engine.register_workflow(legacy_wf)
                legacy_chat_id = str(uuid.uuid4())
                legacy_msgs = [
                    {"role": "user", "content": "Legacy Run #1", "attachments": [], "sources": [], "created_at": 100.0},
                    {"role": "assistant", "content": "Legacy Output #1", "attachments": [], "sources": [], "created_at": 101.0},
                ]
                with _isolated_conn() as conn:
                    conn.execute(
                        "INSERT INTO chats (id, title, messages, updated_at, project, agent_id) VALUES (?, ?, ?, ?, ?, ?)",
                        (
                            legacy_chat_id,
                            "⚡ Legacy Migration Workflow — 2026-12-10",
                            json.dumps(legacy_msgs),
                            101.0,
                            "",
                            "general",
                        ),
                    )
                prior_exec = WorkflowExecutionRecord(
                    execution_id="wf_exec_legacy_prior",
                    workflow_id=legacy_wf.id,
                    status=ExecutionStatus.COMPLETED,
                    started_at=100.0,
                    completed_at=101.0,
                    chat_id=legacy_chat_id,
                    outputs={"_chat_id": legacy_chat_id},
                )
                iso_engine._save_execution(prior_exec)
                rec_migrated = iso_engine.start_execution(legacy_wf.id, inputs={"topic": "Migrated Run #2"})
                self.assertEqual(rec_migrated.chat_id, legacy_chat_id)
                migrated_chat = self.client.get(f"/api/chats/{legacy_chat_id}").json()
                self.assertEqual(migrated_chat["title"], "⚡ Legacy Migration Workflow")
                self.assertEqual(len(migrated_chat["messages"]), 4)
                self.assertEqual(migrated_chat["messages"][0]["content"], "Legacy Run #1")
                self.assertIn("Migrated Run #2", migrated_chat["messages"][2]["content"])

                # 3. Failing workflow creates a chat documenting the failure
                fail_wf = WorkflowDefinition(
                    id="failing-wf-chat",
                    name="Failing Pipeline",
                    trigger_type="manual",
                    initial_step="missing_step",
                    steps=[],
                )
                iso_engine.register_workflow(fail_wf)
                rec_fail = iso_engine.start_execution(fail_wf.id, inputs={})
                self.assertEqual(rec_fail.status, ExecutionStatus.FAILED)
                self.assertIsNotNone(rec_fail.chat_id)
                fail_chat = self.client.get(f"/api/chats/{rec_fail.chat_id}").json()
                self.assertIn("not defined in workflow", fail_chat["messages"][-1]["content"])
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

        # Frontend chat & workflow integration assertions
        repo_root = Path(__file__).resolve().parent.parent
        chat_js = (repo_root / "frontend" / "js" / "chat.js").read_text(encoding="utf-8")
        workflows_js = (repo_root / "frontend" / "js" / "workflows.js").read_text(encoding="utf-8")
        index_html = (repo_root / "frontend" / "index.html").read_text(encoding="utf-8")
        self.assertIn("window.openChatById", chat_js)
        self.assertIn("window.refreshChatHistory", chat_js)
        self.assertIn("open-exec-chat-btn", workflows_js)
        self.assertIn("chat.js?v=2.9.5-chat-unread", index_html)
        self.assertIn("workflows.js?v=2.9.7-workflow-inputs", index_html)

    def test_comm_hub_digest_filters_noise_promos_urls_and_formats_clean_markdown(self):
        """Verify messy multiline subjects, URLs, footer disclaimers, and promo spam produce structured Markdown."""
        from workflows.comm_hub_intelligence import build_deterministic_digest, persist_and_index_knowledge_base

        emails = [
            {
                "id": "e1",
                "account_label": "vignesh.selvaraj@perfient.com",
                "sender": 'The Google Workspace Team <workspace-noreply@google.com>',
                "subject": "[Action Advised] Update privacy setting for Google Search services\nbefore Jan 12, 2027",
                "body_text": (
                    "Action advised before January 12, 2027: Review your Web & App Activity setting.\n"
                    "What this means: settings separate starting January 12, 2027."
                ),
                "is_read": False,
            },
            {
                "id": "e2",
                "account_label": "vignesh.selvaraj@perfient.com",
                "sender": '"Jasmine Mortimer, NXTLX" <jasminemortimer@nxtmilestone.com>',
                "subject": "You are on the NXTLX waiting list for Batch 8",
                "body_text": (
                    "Applications for Batch 7 closed on 26 October, so there is nothing more you need to do right now.\n"
                    "If you have any questions in the meantime, just reply to this email.\n"
                    "If you would rather not be on the list, reply and we will remove you."
                ),
                "is_read": False,
            },
            {
                "id": "e3",
                "account_label": "vignesh.selvaraj@perfient.com",
                "sender": "ava@thedelta.io",
                "subject": "Felix W. Schmitt is happy to connect",
                "body_text": "Felix is happy to connect on angel round introductions.",
                "is_read": False,
            },
            {
                "id": "e4",
                "account_label": "vignesh.selvaraj@perfient.com",
                "sender": "ava@thedelta.io",
                "subject": "Felix W. Schmitt is happy to connect",
                "body_text": "Duplicate thread copy.",
                "is_read": False,
            },
            {
                "id": "e5",
                "account_label": "vignesh.selvaraj@perfient.com",
                "sender": "Google Cloud <googlecloud@google.com>",
                "subject": "Important update to your Google Cloud $300 Free Trial Welcome credit",
                "body_text": (
                    "Google Cloud<https://c.gle/AGSJxQyeYhoXh_t8TzMn8JWZLLt-4ZIO2gjKJnZYsJqX_FHNNrJPgfgCKotObdiAp>\n"
                    "If you'd like to use your credit towards Gemini platform you'll need to upgrade to a paid billing account<https://c.gle/AGSJxQw-i_ZVOOg>."
                ),
                "is_read": False,
            },
        ]

        wa_msgs = [
            {
                "id": "w0",
                "account_label": "Vignesh India",
                "peer_name": "",
                "peer_number": "0",
                "direction": "inbound",
                "body": "System status event",
            },
            {
                "id": "w1",
                "account_label": "Vignesh India",
                "peer_name": "",
                "peer_number": "195219265986781",
                "direction": "inbound",
                "body": "**🎉 As per your request, here are the details: Asset Highlights of Satin Finserv: • Asset type: Senior Secured Bond • Returns: 11.6% YTM • *Maturity tenure:** 18 months",
            },
            {
                "id": "w2",
                "account_label": "Vignesh India",
                "peer_name": "",
                "peer_number": "195219265986781",
                "direction": "inbound",
                "body": "**🎉 As per your request, here are the details: Asset Highlights of Unigold Finance: • Asset type: Senior Secured Bond • Returns: 11.25% YTM • *Maturity tenure:**",
            },
            {
                "id": "w3",
                "account_label": "Vignesh India",
                "peer_name": "",
                "peer_number": "95026889638065",
                "direction": "inbound",
                "body": "Hi Customer, Your credit score is ready 📊 You can check your Credit Score range and improvement tips directly in the app.",
            },
            {
                "id": "w4",
                "account_label": "Vignesh Whatsapp",
                "peer_name": "",
                "peer_number": "120363425354119508",
                "direction": "inbound",
                "body": "Last Saturday we went to this area to see the footfall. Are we going today? They will schedule a meeting with the cafe owner.",
            },
        ]

        digest = build_deterministic_digest(emails, wa_msgs)
        action_titles = [a["title"] for a in digest["action_items"]]
        reminder_titles = [r["title"] for r in digest["reminders"]]

        # Boilerplate, promo spam, and URLs are filtered cleanly
        combined_text = "\n".join(action_titles + reminder_titles)
        self.assertNotIn("nothing more you need to do", combined_text.lower())
        self.assertNotIn("just reply to this email", combined_text.lower())
        self.assertNotIn("remove you", combined_text.lower())
        self.assertNotIn("asset highlights", combined_text.lower())
        self.assertNotIn("credit score is ready", combined_text.lower())
        self.assertNotIn("https://c.gle/", combined_text)
        self.assertNotIn("last saturday we went", " ".join(reminder_titles).lower())

        # Genuine items remain intact
        self.assertTrue(any("Update privacy setting" in t for t in action_titles))
        self.assertTrue(any("Jan 12, 2027" in (r.get("remind_at") or "") for r in digest["reminders"]))

        # Deduplicated email topics & hidden system JID '0' in summary
        self.assertEqual(digest["summary"].count("Felix W. Schmitt is happy to connect"), 1)
        self.assertNotIn("\n0,", digest["summary"])
        self.assertNotIn("Active WhatsApp Chats:** 0", digest["summary"])
        self.assertFalse(any(kb["title"] == "0" for kb in digest["knowledge_base"]))
        self.assertTrue(all("Summary of" not in kb["summary"] for kb in digest["knowledge_base"]))

        temp_dir = Path(tempfile.mkdtemp(prefix="perfient_digest_fmt_"))
        try:
            with patch.object(server, "DATA_DIR", str(temp_dir)):
                kb_res = persist_and_index_knowledge_base(
                    digest,
                    emails=emails,
                    whatsapp_messages=wa_msgs,
                    execution_id="wf_exec_fmt_test",
                )
            digest_md = kb_res["digest_markdown"]
            self.assertIn("# Communication Hub Digest", digest_md)
            self.assertIn("## Executive Summary", digest_md)
            self.assertIn("### Email", digest_md)
            self.assertIn("### WhatsApp", digest_md)
            self.assertNotIn("_email:", digest_md)
            self.assertNotIn("_whatsapp:", digest_md)
            self.assertNotIn("https://c.gle/", digest_md)
            self.assertNotIn("services\nbefore", digest_md)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_async_workflow_run_avoids_timeout_and_completes_with_chat(self):
        """POST /run with async_run=True returns immediately and completes cleanly with a persisted chat."""
        import routers.workflows as workflows_router

        temp_dir = Path(tempfile.mkdtemp(prefix="perfient_async_wf_"))
        temp_wf_id = f"async-timeout-guard-{int(time.time() * 1000)}"
        try:
            db_file = temp_dir / "wf_async_test.sqlite3"

            def _isolated_conn() -> sqlite3.Connection:
                conn = sqlite3.connect(str(db_file), timeout=20, check_same_thread=False)
                conn.row_factory = sqlite3.Row
                return conn

            with (
                patch("workflows.engine.connect_chat_db", _isolated_conn),
                patch.object(server, "_connect_chat_db", _isolated_conn),
            ):
                iso_engine = WorkflowEngine()
                with patch.object(workflows_router, "workflow_engine", iso_engine):
                    async_wf = WorkflowDefinition(
                        id=temp_wf_id,
                        name="Async Non-Blocking Workflow",
                        trigger_type="manual",
                        initial_step="step_one",
                        steps=[
                            WorkflowStep(
                                id="step_one",
                                name="Run Tool Step",
                                type=StepType.TOOL,
                                config={"tool": "list_files"},
                                next_step=None,
                            )
                        ],
                    )
                    iso_engine.register_workflow(async_wf)
                    try:
                        run_res = self.client.post(
                            f"/api/workflows/{temp_wf_id}/run",
                            json={"inputs": {"topic": "Async Verification"}, "async_run": True},
                        )
                        self.assertEqual(run_res.status_code, 200)
                        payload = run_res.json()
                        self.assertTrue(payload.get("ok"))
                        exec_id = payload["execution"]["execution_id"]

                        final_rec = None
                        deadline = time.time() + 10.0
                        while time.time() < deadline:
                            poll_res = self.client.get(f"/api/workflows/executions/{exec_id}")
                            self.assertEqual(poll_res.status_code, 200)
                            cand = poll_res.json()
                            if cand.get("status") not in ("running", "pending"):
                                final_rec = cand
                                break
                            time.sleep(0.05)

                        self.assertIsNotNone(final_rec, "Async workflow did not reach terminal status before timeout")
                        self.assertEqual(final_rec["status"], "completed")
                        chat_id = final_rec.get("chat_id") or (final_rec.get("outputs") or {}).get("_chat_id")
                        self.assertTrue(chat_id)
                        chat_res = self.client.get(f"/api/chats/{chat_id}")
                        self.assertEqual(chat_res.status_code, 200)
                        self.assertIn("Async Non-Blocking Workflow", chat_res.json()["title"])
                    finally:
                        iso_engine.delete_workflow(temp_wf_id)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

        repo_root = Path(__file__).resolve().parent.parent
        nginx_conf = (repo_root / "deployment" / "nginx" / "nginx.conf").read_text(encoding="utf-8")
        workflows_js = (repo_root / "frontend" / "js" / "workflows.js").read_text(encoding="utf-8")
        self.assertIn("location = /api/workflows", nginx_conf)
        self.assertIn("location ^~ /api/workflows/", nginx_conf)
        self.assertIn("proxy_read_timeout 1800s;", nginx_conf)
        self.assertIn("async_run: true", workflows_js)
        self.assertIn("/api/workflows/executions/", workflows_js)
        self.assertEqual(self.client.get("/api/workflows", follow_redirects=False).status_code, 200)
        self.assertEqual(self.client.get("/api/workflows/", follow_redirects=False).status_code, 200)

    def test_python_workflow_inspect_scan_import_and_execute(self):
        """Importing a Python workflow scans vulnerabilities & dependencies, executes in isolation, and cleans up."""
        import io
        import zipfile
        import core.config as core_config
        import routers.workflows as workflows_router

        # 1. Inspect clean .py script with stdlib + installed third-party + missing pkg + env key
        clean_inspect_code = (
            '"""Analyze revenue metrics and generate a digest."""\n'
            "import json\n"
            "import os\n"
            "import yaml\n"
            "import definitely_missing_pkg_perfient_test\n"
            "api_key = os.getenv('PERFIENT_CUSTOM_API_TOKEN')\n"
            "print('ok')\n"
        )
        ins_res = self.client.post(
            "/api/workflows/import/inspect",
            data={"raw_code": clean_inspect_code},
        )
        self.assertEqual(ins_res.status_code, 200)
        ins_data = ins_res.json()
        self.assertTrue(ins_data["ok"])
        self.assertTrue(ins_data["security_report"]["passed"])
        self.assertEqual(ins_data["security_report"]["status"], "verified")
        self.assertIn("definitely_missing_pkg_perfient_test", ins_data["dependencies"]["missing_packages"])
        self.assertIn("pyyaml", ins_data["dependencies"]["installed_packages"])
        self.assertIn("PERFIENT_CUSTOM_API_TOKEN", ins_data["metadata"]["detected_env_keys"])

        # 2. Malicious script is flagged as blocked and rejected on import without force=True
        malicious_code = (
            "import ctypes\n"
            "import os\n"
            "import pickle\n"
            "import subprocess\n"
            "OPENAI_KEY = 'sk-proj-1234567890abcdef1234567890'\n"
            "p = '/etc/passwd'\n"
            "eval('1 + 1')\n"
            "os.system('id')\n"
            "subprocess.run(['echo', 'hi'], shell=True)\n"
            "pickle.loads(b'test')\n"
        )
        mal_ins = self.client.post("/api/workflows/import/inspect", data={"raw_code": malicious_code})
        self.assertEqual(mal_ins.status_code, 200)
        mal_report = mal_ins.json()["security_report"]
        self.assertFalse(mal_report["passed"])
        self.assertEqual(mal_report["status"], "blocked")
        self.assertGreaterEqual(mal_report["critical_count"], 5)

        blocked_imp = self.client.post(
            "/api/workflows/import/python",
            data={"raw_code": malicious_code, "workflow_id": "blocked-test-wf"},
        )
        self.assertEqual(blocked_imp.status_code, 400)
        blocked_json = blocked_imp.json()
        self.assertFalse(blocked_json["ok"])
        self.assertGreaterEqual(len(blocked_json.get("hazards", [])), 5)

        # 3. Inspect .zip archive with local helper module & requirements.txt
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w") as zf:
            zf.writestr("my_bundle/workflow.py", "import helper_mod\nimport json\nprint(helper_mod.greet())\n")
            zf.writestr("my_bundle/helper_mod.py", "def greet():\n    return 'hello from local helper'\n")
            zf.writestr("my_bundle/requirements.txt", "requests>=2.31.0\n")
        zip_buf.seek(0)
        zip_ins = self.client.post(
            "/api/workflows/import/inspect",
            files={"file": ("my_bundle.zip", zip_buf.getvalue(), "application/zip")},
        )
        self.assertEqual(zip_ins.status_code, 200)
        zip_deps = zip_ins.json()["dependencies"]
        self.assertIn("helper_mod", zip_deps["local"])
        self.assertNotIn("helper_mod", zip_deps["missing_packages"])
        req_entries = [d for d in zip_deps["third_party"] if d["package_name"] == "requests"]
        self.assertEqual(len(req_entries), 1)
        self.assertEqual(req_entries[0]["spec"], "requests>=2.31.0")

        # 4. Import, execute end-to-end, verify stdout -> Chat, and delete with script cleanup
        temp_dir = Path(tempfile.mkdtemp(prefix="perfient_py_wf_"))
        try:
            db_file = temp_dir / "py_wf_test.sqlite3"
            iso_workflows_dir = temp_dir / "workflows_root"

            def _isolated_conn() -> sqlite3.Connection:
                conn = sqlite3.connect(str(db_file), timeout=20, check_same_thread=False)
                conn.row_factory = sqlite3.Row
                return conn

            with (
                patch.object(core_config, "WORKFLOWS_DIR", iso_workflows_dir),
                patch("workflows.engine.connect_chat_db", _isolated_conn),
                patch.object(server, "_connect_chat_db", _isolated_conn),
            ):
                iso_engine = WorkflowEngine()
                with patch.object(workflows_router, "workflow_engine", iso_engine):
                    runnable_script = (
                        "# Title: Quarterly Python Digest\n"
                        '"""Generates a markdown summary from inputs."""\n'
                        "import json, os\n"
                        "inputs = json.loads(os.environ.get('PERFIENT_WORKFLOW_INPUTS', '{}'))\n"
                        "print(f\"# Digest Report\\nTopic: {inputs.get('topic', 'N/A')}\")\n"
                    )
                    imp_res = self.client.post(
                        "/api/workflows/import/python",
                        data={
                            "raw_code": runnable_script,
                            "workflow_id": "quarterly-python-digest",
                            "name": "Quarterly Python Digest",
                            "trigger_type": "manual",
                        },
                    )
                    self.assertEqual(imp_res.status_code, 200)
                    imp_payload = imp_res.json()
                    self.assertTrue(imp_payload["ok"])
                    wf_id = imp_payload["workflow"]["id"]
                    script_dir = iso_workflows_dir / "scripts" / wf_id
                    self.assertTrue((script_dir / "workflow.py").is_file())

                    run_res = self.client.post(
                        f"/api/workflows/{wf_id}/run",
                        json={"inputs": {"topic": "Sales Q4"}},
                    )
                    self.assertEqual(run_res.status_code, 200)
                    exec_rec = run_res.json()["execution"]
                    self.assertEqual(exec_rec["status"], "completed")
                    step_out = exec_rec["step_results"]["run_python_script"]["output"]
                    self.assertIn("Topic: Sales Q4", step_out["content"])

                    chat_id = exec_rec.get("chat_id")
                    self.assertTrue(chat_id)
                    chat_res = self.client.get(f"/api/chats/{chat_id}")
                    self.assertEqual(chat_res.status_code, 200)
                    self.assertIn("Topic: Sales Q4", chat_res.json()["messages"][-1]["content"])

                    del_res = self.client.delete(f"/api/workflows/{wf_id}")
                    self.assertEqual(del_res.status_code, 200)
                    self.assertFalse(script_dir.exists())
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

        repo_root = Path(__file__).resolve().parent.parent
        hub_js = (repo_root / "frontend" / "js" / "hub.js").read_text(encoding="utf-8")
        workflows_js = (repo_root / "frontend" / "js" / "workflows.js").read_text(encoding="utf-8")
        self.assertIn("Import Python Workflow", hub_js)
        self.assertIn("/api/workflows/import/inspect", hub_js)
        self.assertIn("/api/workflows/import/python", hub_js)
        self.assertIn("case 'python':", workflows_js)

    def test_configured_workflow_inputs_for_manual_cron_and_chat_unread_notifications(self):
        """Configured workflow default_inputs feed manual & cron runs without prompt popups, and chat tracks unread notifications."""
        from datetime import datetime, timezone
        import core.config as core_config
        import routers.workflows as workflows_router

        temp_dir = Path(tempfile.mkdtemp(prefix="perfient_inputs_unread_"))
        try:
            db_file = temp_dir / "wf_inputs_unread.sqlite3"
            iso_workflows_dir = temp_dir / "workflows_root"

            def _isolated_conn() -> sqlite3.Connection:
                conn = sqlite3.connect(str(db_file), timeout=20, check_same_thread=False)
                conn.row_factory = sqlite3.Row
                return conn

            with (
                patch.object(core_config, "WORKFLOWS_DIR", iso_workflows_dir),
                patch("workflows.engine.connect_chat_db", _isolated_conn),
                patch.object(server, "_connect_chat_db", _isolated_conn),
            ):
                iso_engine = WorkflowEngine()
                if "comm-hub-intelligence" in iso_engine._definitions:
                    iso_engine._definitions["comm-hub-intelligence"].enabled = False
                with patch.object(workflows_router, "workflow_engine", iso_engine):
                    script_code = (
                        "import json, os\n"
                        "inp = json.loads(os.environ.get('PERFIENT_WORKFLOW_INPUTS', '{}'))\n"
                        "print(f\"topic={inp.get('topic')} limit={inp.get('limit')} trig={inp.get('_trigger', 'manual')}\")\n"
                    )
                    imp_res = self.client.post(
                        "/api/workflows/import/python",
                        data={
                            "raw_code": script_code,
                            "workflow_id": "configured-cron-inputs-wf",
                            "name": "Configured Cron Inputs WF",
                            "trigger_type": "scheduled",
                            "schedule": "0 8 * * *",
                            "default_inputs": json.dumps({"topic": "Configured Cron Topic", "limit": 5}),
                        },
                    )
                    self.assertEqual(imp_res.status_code, 200)
                    wf_payload = imp_res.json()["workflow"]
                    self.assertEqual(wf_payload["default_inputs"], {"topic": "Configured Cron Topic", "limit": 5})

                    # 1. Manual run with empty inputs inherits default_inputs
                    manual_res = self.client.post(
                        "/api/workflows/configured-cron-inputs-wf/run",
                        json={"inputs": {}},
                    )
                    self.assertEqual(manual_res.status_code, 200)
                    manual_rec = manual_res.json()["execution"]
                    self.assertEqual(manual_rec["status"], "completed")
                    self.assertIn(
                        "topic=Configured Cron Topic limit=5 trig=manual",
                        manual_rec["step_results"]["run_python_script"]["output"]["content"],
                    )
                    chat_id = manual_rec["chat_id"]
                    self.assertTrue(chat_id)

                    # 2. Scheduled cron run inherits default_inputs and appends to same chat
                    dt_8am = datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc)
                    triggered = iso_engine.run_due_scheduled_workflows(now=dt_8am, async_exec=False)
                    self.assertEqual(len(triggered), 1)
                    cron_rec = triggered[0]
                    self.assertEqual(cron_rec.chat_id, chat_id)
                    self.assertIn(
                        "topic=Configured Cron Topic limit=5 trig=scheduled",
                        cron_rec.step_results["run_python_script"].output["content"],
                    )

                    # 3. Chat has unread_count == 2 after 2 background runs
                    list_res = self.client.get("/api/chats")
                    self.assertEqual(list_res.status_code, 200)
                    list_data = list_res.json()
                    self.assertGreaterEqual(list_data["total_unread"], 2)
                    chat_entry = next(c for c in list_data["chats"] if c["id"] == chat_id)
                    self.assertEqual(chat_entry["unread_count"], 2)

                    # 4. GET /api/chats/{id} does not prematurely clear unread_count
                    get_res = self.client.get(f"/api/chats/{chat_id}")
                    self.assertEqual(get_res.status_code, 200)
                    self.assertEqual(get_res.json()["unread_count"], 2)

                    # 5. POST /api/chats/{id}/read marks chat read
                    read_res = self.client.post(f"/api/chats/{chat_id}/read")
                    self.assertEqual(read_res.status_code, 200)
                    self.assertEqual(read_res.json()["unread_count"], 0)

                    after_list = self.client.get("/api/chats").json()
                    self.assertEqual(after_list["total_unread"], 0)
                    after_entry = next(c for c in after_list["chats"] if c["id"] == chat_id)
                    self.assertEqual(after_entry["unread_count"], 0)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

        # Frontend assertions: no prompt popup on runWorkflowPrompt, input fields present, unread badges wired
        repo_root = Path(__file__).resolve().parent.parent
        workflows_js = (repo_root / "frontend" / "js" / "workflows.js").read_text(encoding="utf-8")
        hub_js = (repo_root / "frontend" / "js" / "hub.js").read_text(encoding="utf-8")
        chat_js = (repo_root / "frontend" / "js" / "chat.js").read_text(encoding="utf-8")
        common_js = (repo_root / "frontend" / "js" / "common.js").read_text(encoding="utf-8")
        index_html = (repo_root / "frontend" / "index.html").read_text(encoding="utf-8")

        run_fn_segment = workflows_js.split("window.runWorkflowPrompt =", 1)[1].split("async function openApprovalModal", 1)[0]
        self.assertNotIn("prompt(", run_fn_segment)
        self.assertIn("default_inputs_raw", hub_js)
        self.assertIn("wf-py-default-inputs", hub_js)
        self.assertIn("chat-unread-badge", index_html)
        self.assertIn("updateUnreadNotificationUI", chat_js)
        self.assertIn("/read", chat_js)
        self.assertIn("onChatViewActivated", chat_js)
        self.assertIn("onChatViewActivated", common_js)

    def test_workflow_save_accepts_null_event_trigger_and_schedule(self):
        """WorkflowDefinition and /api/extensions accept null/None for schedule and event_trigger."""
        wf_id = "null-trigger-save-test"
        wf = WorkflowDefinition.model_validate(
            {
                "id": wf_id,
                "name": "Null Trigger Test",
                "description": None,
                "category": None,
                "trigger_type": "manual",
                "schedule": None,
                "event_trigger": None,
                "steps": [],
            }
        )
        self.assertEqual(wf.schedule, "")
        self.assertEqual(wf.event_trigger, "")
        self.assertEqual(wf.description, "")
        self.assertEqual(wf.category, "")

        # Clean up any leftover from previous runs
        self.client.delete(f"/api/extensions/workflow/{wf_id}")

        try:
            create_res = self.client.post(
                "/api/extensions",
                json={
                    "kind": "workflow",
                    "values": {
                        "id": wf_id,
                        "name": "Null Trigger Test",
                        "description": "",
                        "category": "Automation",
                        "trigger_type": "manual",
                        "schedule": None,
                        "event_trigger": None,
                        "steps": [],
                    },
                },
            )
            self.assertEqual(create_res.status_code, 200, create_res.text)

            update_res = self.client.put(
                f"/api/extensions/workflow/{wf_id}",
                json={
                    "kind": "workflow",
                    "values": {
                        "id": wf_id,
                        "name": "Null Trigger Test Updated",
                        "description": None,
                        "category": "Automation",
                        "trigger_type": "manual",
                        "schedule": None,
                        "event_trigger": None,
                        "steps": [],
                    },
                },
            )
            self.assertEqual(update_res.status_code, 200, update_res.text)
        finally:
            self.client.delete(f"/api/extensions/workflow/{wf_id}")

        repo_root = Path(__file__).resolve().parent.parent
        hub_js = (repo_root / "frontend" / "js" / "hub.js").read_text(encoding="utf-8")
        self.assertIn("values.schedule = field('schedule') || '';", hub_js)
        self.assertIn("values.event_trigger = field('event_trigger') || '';", hub_js)


if __name__ == "__main__":
    unittest.main()
