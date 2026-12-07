"""
Unit and integration tests for PerfientOS Workflow Orchestrator and API.
"""
import os
import sys
import unittest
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


if __name__ == "__main__":
    unittest.main()
