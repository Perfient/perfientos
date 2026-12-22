import importlib.util
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import server  # noqa: E402
from core.apps.manager import app_manager  # noqa: E402

code_router_mod = app_manager.get_app_module("code")
if code_router_mod is None:
    _CODE_ROUTER_PATH = REPO_ROOT / "data" / "apps" / "code" / "backend" / "router.py"
    _spec = importlib.util.spec_from_file_location("code_studio_router", _CODE_ROUTER_PATH)
    code_router_mod = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(code_router_mod)


class TestCodeStudioAntigravityIDE(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(server.app)

    def test_workspace_roots_tree_file_crud_and_security(self):
        temp_dir = Path(tempfile.mkdtemp(prefix="perfient_cs_ws_"))
        try:
            apps_dir = temp_dir / "apps"
            agents_dir = temp_dir / "agents"
            workflows_dir = temp_dir / "workflows"
            skills_dir = temp_dir / "skills"
            plugins_dir = temp_dir / "plugins"
            for d in (apps_dir, agents_dir, workflows_dir, skills_dir, plugins_dir):
                d.mkdir(parents=True, exist_ok=True)

            aliases = {
                "apps": ("PerfientOS Apps", apps_dir, "Apps"),
                "agents": ("PerfientOS Agents", agents_dir, "Agents"),
                "workflows": ("PerfientOS Workflows", workflows_dir, "Workflows"),
                "skills": ("PerfientOS Skills", skills_dir, "Skills"),
                "plugins": ("PerfientOS Plugins", plugins_dir, "Plugins"),
                "data": ("PerfientOS Data Root", temp_dir, "Data"),
            }
            with (
                patch.object(code_router_mod, "PERFIENT_DATA_ROOT", temp_dir),
                patch.object(code_router_mod, "APP_MANIFEST_DIR", apps_dir),
                patch.object(code_router_mod, "AGENTS_DIR", agents_dir),
                patch.object(code_router_mod, "WORKFLOWS_DIR", workflows_dir),
                patch.object(code_router_mod, "SKILLS_DIR", skills_dir),
                patch.object(code_router_mod, "PLUGIN_MANIFEST_DIR", plugins_dir),
                patch.object(code_router_mod, "_WORKSPACE_ROOT_ALIASES", aliases),
            ):
                roots_res = self.client.get("/api/code/workspace/roots")
                self.assertEqual(roots_res.status_code, 200)
                root_ids = {r["id"] for r in roots_res.json()["roots"]}
                self.assertEqual(root_ids, {"apps", "agents", "workflows", "skills", "plugins", "data"})

                # Create folder + file + read + search + delete
                mk_res = self.client.post("/api/code/workspace/mkdir", json={"project_path": "apps", "path": "demo-app/frontend"})
                self.assertEqual(mk_res.status_code, 200)

                wr_res = self.client.post(
                    "/api/code/workspace/file",
                    json={"project_path": "apps", "path": "demo-app/frontend/index.html", "content": "<h1>Demo App</h1>"},
                )
                self.assertEqual(wr_res.status_code, 200)

                tree_res = self.client.get("/api/code/workspace/tree", params={"project_path": "apps", "depth": 4})
                self.assertEqual(tree_res.status_code, 200)
                self.assertEqual(tree_res.json()["entries"][0]["name"], "demo-app")

                rd_res = self.client.get("/api/code/workspace/file", params={"project_path": "apps", "path": "demo-app/frontend/index.html"})
                self.assertEqual(rd_res.status_code, 200)
                self.assertIn("<h1>Demo App</h1>", rd_res.json()["content"])

                srch_res = self.client.get("/api/code/workspace/search", params={"project_path": "apps", "query": "Demo App"})
                self.assertEqual(srch_res.status_code, 200)
                self.assertTrue(any(m["path"] == "demo-app/frontend/index.html" for m in srch_res.json()["matches"]))

                # Security: block .env writes and path traversal
                env_res = self.client.post(
                    "/api/code/workspace/file",
                    json={"project_path": "apps", "path": ".env", "content": "SECRET=123"},
                )
                self.assertEqual(env_res.status_code, 400)

                trav_res = self.client.get("/api/code/workspace/file", params={"project_path": "apps", "path": "../../etc/passwd"})
                self.assertEqual(trav_res.status_code, 400)

                del_res = self.client.delete("/api/code/workspace/item", params={"project_path": "apps", "path": "demo-app"})
                self.assertEqual(del_res.status_code, 200)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_perfient_scaffold_and_validate_app_agent_workflow_skill(self):
        temp_dir = Path(tempfile.mkdtemp(prefix="perfient_cs_scaffold_"))
        try:
            apps_dir = temp_dir / "apps"
            agents_dir = temp_dir / "agents"
            workflows_dir = temp_dir / "workflows"
            skills_dir = temp_dir / "skills"
            plugins_dir = temp_dir / "plugins"
            for d in (apps_dir, agents_dir, workflows_dir, skills_dir, plugins_dir):
                d.mkdir(parents=True, exist_ok=True)

            aliases = {
                "apps": ("PerfientOS Apps", apps_dir, "Apps"),
                "agents": ("PerfientOS Agents", agents_dir, "Agents"),
                "workflows": ("PerfientOS Workflows", workflows_dir, "Workflows"),
                "skills": ("PerfientOS Skills", skills_dir, "Skills"),
                "plugins": ("PerfientOS Plugins", plugins_dir, "Plugins"),
                "data": ("PerfientOS Data Root", temp_dir, "Data"),
            }
            with (
                patch.object(code_router_mod, "PERFIENT_DATA_ROOT", temp_dir),
                patch.object(code_router_mod, "APP_MANIFEST_DIR", apps_dir),
                patch.object(code_router_mod, "AGENTS_DIR", agents_dir),
                patch.object(code_router_mod, "WORKFLOWS_DIR", workflows_dir),
                patch.object(code_router_mod, "SKILLS_DIR", skills_dir),
                patch.object(code_router_mod, "PLUGIN_MANIFEST_DIR", plugins_dir),
                patch.object(code_router_mod, "_WORKSPACE_ROOT_ALIASES", aliases),
            ):
                # 1. App
                app_res = self.client.post(
                    "/api/code/perfient/scaffold",
                    json={"kind": "app", "id": "test-crm", "name": "Test CRM", "description": "CRM app"},
                )
                self.assertEqual(app_res.status_code, 200, app_res.text)
                val_app = self.client.post("/api/code/perfient/validate", json={"project_path": "apps/test-crm"})
                self.assertEqual(val_app.status_code, 200)
                self.assertTrue(val_app.json()["ready"])

                # 2. Agent
                ag_res = self.client.post(
                    "/api/code/perfient/scaffold",
                    json={"kind": "agent", "id": "legal-bot", "name": "Legal Bot"},
                )
                self.assertEqual(ag_res.status_code, 200)
                val_ag = self.client.post("/api/code/perfient/validate", json={"project_path": "agents/legal-bot"})
                self.assertEqual(val_ag.status_code, 200)
                self.assertTrue(val_ag.json()["ready"])

                # 3. Workflow (YAML + Python)
                wf_yaml_res = self.client.post(
                    "/api/code/perfient/scaffold",
                    json={"kind": "workflow", "id": "daily-digest", "name": "Daily Digest", "workflow_format": "yaml"},
                )
                self.assertEqual(wf_yaml_res.status_code, 200)
                wf_py_res = self.client.post(
                    "/api/code/perfient/scaffold",
                    json={"kind": "workflow", "id": "py-digest", "name": "Py Digest", "workflow_format": "python"},
                )
                self.assertEqual(wf_py_res.status_code, 200)
                val_wf = self.client.post("/api/code/perfient/validate", json={"project_path": "workflows"})
                self.assertEqual(val_wf.status_code, 200)
                self.assertTrue(val_wf.json()["ready"])

                # 4. Skill
                sk_res = self.client.post(
                    "/api/code/perfient/scaffold",
                    json={"kind": "skill", "id": "pdf-extract", "name": "PDF Extract"},
                )
                self.assertEqual(sk_res.status_code, 200)
                val_sk = self.client.post("/api/code/perfient/validate", json={"project_path": "skills"})
                self.assertEqual(val_sk.status_code, 200)
                self.assertTrue(val_sk.json()["ready"])
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_frontend_ide_workbench_present(self):
        index_html = (REPO_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        code_js = (REPO_ROOT / "frontend" / "js" / "code_studio.js").read_text(encoding="utf-8")
        self.assertIn("code-ide-workbench", index_html)
        self.assertIn("code-explorer-pane", index_html)
        self.assertIn("code-editor-pane", index_html)
        self.assertIn("code-agent-pane", index_html)
        self.assertIn("code-scaffold-dialog", index_html)
        self.assertIn("code_studio.js?v=3.0.1-apply-fix", index_html)
        self.assertIn("/api/code/workspace/tree", code_js)
        self.assertIn("/api/code/perfient/scaffold", code_js)
        self.assertIn("/api/code/perfient/register", code_js)
        self.assertIn("cleanParsedPathOrCmd", code_js)

    def test_apply_strips_markdown_and_avoids_prefix_doubling(self):
        temp_dir = Path(tempfile.mkdtemp(prefix="perfient_cs_apply_"))
        try:
            apps_dir = temp_dir / "apps"
            apps_dir.mkdir(parents=True, exist_ok=True)
            aliases = {
                "apps": ("PerfientOS Apps", apps_dir, "Apps"),
                "data": ("PerfientOS Data Root", temp_dir, "Data"),
            }
            with (
                patch.object(code_router_mod, "PERFIENT_DATA_ROOT", temp_dir),
                patch.object(code_router_mod, "APP_MANIFEST_DIR", apps_dir),
                patch.object(code_router_mod, "_WORKSPACE_ROOT_ALIASES", aliases),
            ):
                res = self.client.post(
                    "/api/code/apply",
                    json={
                        "project_path": "apps",
                        "user_approved": True,
                        "files": [
                            {"path": "data/apps/world-clock/perfient.yaml**", "content": "id: world-clock\nname: World Clock\n"},
                            {"path": "apps/world-clock/frontend/index.html**", "content": "<h1>World Clock</h1>"},
                        ],
                    },
                )
                self.assertEqual(res.status_code, 200, res.text)
                self.assertEqual(
                    res.json()["written"],
                    ["world-clock/perfient.yaml", "world-clock/frontend/index.html"],
                )
                self.assertTrue((apps_dir / "world-clock" / "perfient.yaml").is_file())
                self.assertTrue((apps_dir / "world-clock" / "frontend" / "index.html").is_file())
                self.assertFalse((apps_dir / "data").exists())

                # Also verify read_workspace_file resolves both normalized and prefixed paths
                rd1 = self.client.get(
                    "/api/code/workspace/file",
                    params={"project_path": "apps", "path": "data/apps/world-clock/perfient.yaml"},
                )
                self.assertEqual(rd1.status_code, 200, rd1.text)
                rd2 = self.client.get(
                    "/api/code/workspace/file",
                    params={"project_path": "data/apps", "path": "world-clock/perfient.yaml"},
                )
                self.assertEqual(rd2.status_code, 200, rd2.text)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
