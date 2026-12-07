"""

Unit & Integration Test Suite for PerfientOS App Package Framework,

Security Hazard Scanner, Developer SDK, and Dynamic Component Aggregation.

"""

from __future__ import annotations

import os

import shutil

import sys

import tempfile

import unittest

from pathlib import Path



# Add src to sys.path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))



from fastapi.testclient import TestClient



import server

from core.apps.manager import AppManager

from core.apps.models import HazardCategory, HazardSeverity, SecurityStatus

from core.apps.scanner import AppSecurityScanner

from routers.workflows import workflow_engine





class TestAppPackageFramework(unittest.TestCase):

    @classmethod

    def setUpClass(cls):

        cls.client = TestClient(server.app)



    def setUp(self):

        self.temp_dir = tempfile.mkdtemp(prefix="perfient_test_apps_")

        self.apps_dir = Path(self.temp_dir) / "apps"

        self.apps_dir.mkdir(parents=True)

        self.manager = AppManager(apps_dir=self.apps_dir)



    def tearDown(self):

        shutil.rmtree(self.temp_dir, ignore_errors=True)



    def _create_sample_app(self, app_id: str = "demo-app", malicious_code: str | None = None) -> Path:

        """Create a mock app package directory."""

        pkg_dir = Path(self.temp_dir) / app_id

        pkg_dir.mkdir(parents=True, exist_ok=True)

        (pkg_dir / "agents" / f"{app_id}-agent").mkdir(parents=True, exist_ok=True)

        (pkg_dir / "skills").mkdir(parents=True, exist_ok=True)

        (pkg_dir / "workflows").mkdir(parents=True, exist_ok=True)

        (pkg_dir / "connectors").mkdir(parents=True, exist_ok=True)

        (pkg_dir / "backend").mkdir(parents=True, exist_ok=True)



        (pkg_dir / "perfient.yaml").write_text(

            f"""id: {app_id}

name: Demo App

version: 1.0.0

description: A mock enterprise app.

author: TestAuthor

category: Operations

runtime: python:3.12

entrypoints:

  backend: backend/router.py

""",

            encoding="utf-8",

        )



        (pkg_dir / "permissions.yaml").write_text(

            """storage:

  read: [/data/demo]

  write: [/app-data/demo]

models:

  chat: [Qwen2.5-VL-7B-Instruct-GGUF]

tools: [search_documents]

""",

            encoding="utf-8",

        )



        # Agent

        (pkg_dir / "agents" / f"{app_id}-agent" / "agent.yaml").write_text(

            f"""id: {app_id}-agent

name: Demo Agent

tools: [search_documents]

skills: [demo-skill]

""",

            encoding="utf-8",

        )

        (pkg_dir / "agents" / f"{app_id}-agent" / "prompt.md").write_text(

            "You are a demo agent.\n",

            encoding="utf-8",

        )



        # Skill

        (pkg_dir / "skills" / "demo-skill.md").write_text(

            """---

name: demo-skill

title: Demo Capability

description: A test capability

tools: [search_documents]

---

When the user asks for a demo:

1. Provide a concise response.

""",

            encoding="utf-8",

        )



        # Workflow

        (pkg_dir / "workflows" / "demo-wf.yaml").write_text(

            """id: demo-wf

name: Demo Automation

description: Test workflow

steps:

  - id: step_one

    name: First Step

    type: model

    config:

      task: chat

      system_prompt: "Perform step one."

    next_step: null

""",

            encoding="utf-8",

        )



        # Connector

        (pkg_dir / "connectors" / "demo-conn.yaml").write_text(

            """id: demo-conn

name: Demo Connector

type: webhook

endpoint_url: https://example.com/api

""",

            encoding="utf-8",

        )



        # Backend router

        code = malicious_code or "from fastapi import APIRouter\nrouter = APIRouter()\n"

        (pkg_dir / "backend" / "router.py").write_text(code, encoding="utf-8")



        return pkg_dir



    def test_scanner_clean_app(self):

        pkg = self._create_sample_app("clean-app")

        report = AppSecurityScanner.scan_package(pkg)

        self.assertTrue(report.passed)

        self.assertEqual(report.status, SecurityStatus.VERIFIED)

        self.assertEqual(report.score, 100)

        self.assertEqual(len(report.hazards), 0)



    def test_scanner_detects_eval_injection(self):

        pkg = self._create_sample_app("eval-app", malicious_code="def run(u): return eval(u)\n")

        report = AppSecurityScanner.scan_package(pkg)

        self.assertFalse(report.passed)

        self.assertEqual(report.status, SecurityStatus.BLOCKED)

        self.assertTrue(any(h.category == HazardCategory.CODE_INJECTION for h in report.hazards))



    def test_scanner_detects_shell_execution(self):

        pkg = self._create_sample_app("shell-app", malicious_code="import os\ndef run(cmd): os.system(cmd)\n")

        report = AppSecurityScanner.scan_package(pkg)

        self.assertFalse(report.passed)

        self.assertEqual(report.status, SecurityStatus.BLOCKED)

        self.assertTrue(any(h.category == HazardCategory.SUBPROCESS_EXECUTION for h in report.hazards))



    def test_scanner_detects_hardcoded_secret(self):

        pkg = self._create_sample_app(

            "secret-app",

            malicious_code="API_KEY = 'sk-1234567890abcdef1234567890abcdef1234567890'\n",

        )

        report = AppSecurityScanner.scan_package(pkg)

        self.assertFalse(report.passed)

        self.assertEqual(report.status, SecurityStatus.BLOCKED)

        self.assertTrue(any(h.category == HazardCategory.HARDCODED_SECRET for h in report.hazards))



    def test_scanner_detects_path_traversal(self):

        pkg = self._create_sample_app(

            "traversal-app",

            malicious_code="def read(): return open('/etc/shadow').read()\n",

        )

        report = AppSecurityScanner.scan_package(pkg)

        self.assertFalse(report.passed)

        self.assertEqual(report.status, SecurityStatus.BLOCKED)

        self.assertTrue(any(h.category == HazardCategory.PATH_TRAVERSAL for h in report.hazards))



    def test_package_import_and_component_discovery(self):

        pkg = self._create_sample_app("ops-suite")

        res = self.manager.import_package_from_directory(pkg)

        self.assertEqual(res.manifest.id, "ops-suite")

        self.assertEqual(res.agents_count, 1)

        self.assertEqual(res.skills_count, 1)

        self.assertEqual(res.workflows_count, 1)

        self.assertEqual(res.connectors_count, 1)

        self.assertTrue(res.enabled)



        # Verify listed apps

        apps = self.manager.list_apps()

        self.assertTrue(any(a.manifest.id == "ops-suite" for a in apps))



    def test_app_lifecycle_toggle(self):

        pkg = self._create_sample_app("lifecycle-app")

        self.manager.import_package_from_directory(pkg)

        

        # Test disable

        self.manager.disable_app("lifecycle-app")

        app = self.manager.get_app("lifecycle-app")

        self.assertFalse(app.enabled)



        # Test enable

        self.manager.enable_app("lifecycle-app")

        app = self.manager.get_app("lifecycle-app")

        self.assertTrue(app.enabled)



    def test_rest_api_endpoints(self):

        # 1. GET /api/apps

        res = self.client.get("/api/apps")

        self.assertEqual(res.status_code, 200)

        self.assertIsInstance(res.json(), list)



        # 2. POST /api/apps/scan on directory

        sample_pkg = self._create_sample_app("api-test-app")

        scan_res = self.client.post("/api/apps/scan", data={"path": str(sample_pkg)})

        self.assertEqual(scan_res.status_code, 200)

        self.assertTrue(scan_res.json()["passed"])



        # 3. POST /api/apps/import

        import_res = self.client.post("/api/apps/import", data={"path": str(sample_pkg)})

        self.assertEqual(import_res.status_code, 200)

        self.assertEqual(import_res.json()["app"]["manifest"]["id"], "api-test-app")



        # 4. GET /api/apps/{app_id}

        get_res = self.client.get("/api/apps/api-test-app")

        self.assertEqual(get_res.status_code, 200)

        self.assertEqual(get_res.json()["manifest"]["name"], "Demo App")



        # 5. Disable / Enable

        dis_res = self.client.post("/api/apps/api-test-app/disable")

        self.assertEqual(dis_res.status_code, 200)

        self.assertFalse(dis_res.json()["enabled"])



        en_res = self.client.post("/api/apps/api-test-app/enable")

        self.assertEqual(en_res.status_code, 200)

        self.assertTrue(en_res.json()["enabled"])



        # 6. DELETE /api/apps/{app_id} (Uninstall)

        del_res = self.client.delete("/api/apps/api-test-app")

        self.assertEqual(del_res.status_code, 200)

        self.assertTrue(del_res.json()["uninstalled"])

        self.assertFalse((self.apps_dir / "api-test-app").exists())

        self.assertIsNone(self.manager.get_app("api-test-app"))





    def test_disk_app_auto_discovery(self):

        # Directly place an app directory into apps_dir without DB insert

        disk_pkg = self.apps_dir / "disk-discovered-app"

        disk_pkg.mkdir(parents=True)

        (disk_pkg / "perfient.yaml").write_text(

            "id: disk-discovered-app\nname: Disk Discovered\nversion: 1.0.0\nruntime: python:3.12\n",

            encoding="utf-8",

        )

        (disk_pkg / "permissions.yaml").write_text("{}\n", encoding="utf-8")



        # Calling list_apps() must auto-discover and register it

        apps = self.manager.list_apps()

        self.assertTrue(any(a.manifest.id == "disk-discovered-app" for a in apps))



    def test_uninstalled_packages_and_install_lifecycle(self):

        # Create a sample app zip in packages_dir

        sample = self._create_sample_app("pkg-lifecycle-app")

        import zipfile

        zip_path = self.manager.packages_dir / "pkg-lifecycle-app.zip"

        with zipfile.ZipFile(zip_path, "w") as zf:

            for root, _, files in os.walk(sample):

                for f in files:

                    full = Path(root) / f

                    zf.write(full, arcname=full.relative_to(sample))



        # 1. Since it is not in apps_dir, it must appear in list_uninstalled_packages

        uninstalled = self.manager.list_uninstalled_packages()

        self.assertTrue(any(u["id"] == "pkg-lifecycle-app" for u in uninstalled))



        # 2. Install package by id

        installed = self.manager.install_package_by_id("pkg-lifecycle-app")

        self.assertEqual(installed.manifest.id, "pkg-lifecycle-app")

        self.assertTrue((self.apps_dir / "pkg-lifecycle-app").is_dir())



        # 3. Now it must NOT be in list_uninstalled_packages

        uninstalled_after = self.manager.list_uninstalled_packages()

        self.assertFalse(any(u["id"] == "pkg-lifecycle-app" for u in uninstalled_after))



        # 4. Uninstall app removes folder from apps_dir, but leaves zip in packages_dir

        self.manager.uninstall_app("pkg-lifecycle-app")

        self.assertFalse((self.apps_dir / "pkg-lifecycle-app").exists())

        self.assertTrue(zip_path.exists())



        # 5. It must reappear in list_uninstalled_packages

        uninstalled_final = self.manager.list_uninstalled_packages()

        self.assertTrue(any(u["id"] == "pkg-lifecycle-app" for u in uninstalled_final))






    def test_dynamic_container_runtime_lifecycle(self):
        # Create an app package with a docker-compose.yml and compose entrypoint
        pkg_dir = self._create_sample_app("runtime-app")
        (pkg_dir / "docker-compose.yml").write_text(
            """services:\n  runtime-runner:\n    image: python:3.12-slim\n    command: [\"sleep\", \"infinity\"]\n""",
            encoding="utf-8",
        )
        (pkg_dir / "perfient.yaml").write_text(
            """id: runtime-app\nname: Runtime App\nversion: 1.0.0\nruntime: python:3.12\nentrypoints:\n  backend: backend/router.py\n  compose: docker-compose.yml\n""",
            encoding="utf-8",
        )
        report = AppSecurityScanner.scan_package(pkg_dir)
        self.assertTrue(report.passed)

        # Import package
        info = self.manager.import_package_from_directory(pkg_dir)
        self.assertEqual(info.manifest.entrypoints.compose, "docker-compose.yml")

        # Test compose file resolution
        compose_file = self.manager._get_app_compose_file("runtime-app")
        self.assertIsNotNone(compose_file)
        self.assertTrue(compose_file.is_file())

        # Test start and stop runtime helpers (should gracefully execute/handle return code)
        self.assertIsInstance(self.manager.start_app_runtime("runtime-app"), bool)
        self.assertIsInstance(self.manager.stop_app_runtime("runtime-app"), bool)

        # Test toggle lifecycle triggers
        self.manager.disable_app("runtime-app")
        self.manager.enable_app("runtime-app")
        self.manager.uninstall_app("runtime-app")
        self.assertFalse((self.apps_dir / "runtime-app").exists())

    def test_my_finance_app_mounts_and_crud(self):
        from unittest.mock import patch
        from core.apps.manager import app_manager as global_app_manager

        repo_root = Path(__file__).resolve().parent.parent
        my_finance_dir = repo_root / "data" / "apps" / "my-finance"
        self.assertTrue(my_finance_dir.is_dir())

        report = AppSecurityScanner.scan_package(my_finance_dir)
        self.assertTrue(report.passed, msg=f"Hazards: {report.hazards}")
        self.assertEqual(report.status, SecurityStatus.VERIFIED)
        self.assertEqual(report.score, 100)

        global_app_manager.mount_installed_apps(server.app)
        mod = global_app_manager.get_app_module("my-finance")
        self.assertIsNotNone(mod)

        # Verify static frontend is served at /apps/my-finance/
        html_res = self.client.get("/apps/my-finance/")
        self.assertEqual(html_res.status_code, 200)
        self.assertIn("My Finance", html_res.text)
        self.assertIn('credentials: "same-origin"', html_res.text)

        # Isolate SQLite DB writes to temp_dir and exercise full CRUD
        temp_db_dir = Path(self.temp_dir) / "finance_db"
        temp_db_dir.mkdir(parents=True, exist_ok=True)
        with patch.object(mod.sdk.database, "_db_dir", temp_db_dir):
            mod.initialize_database()

            sum_res = self.client.get("/api/my-finance/summary?month=2026-12")
            self.assertEqual(sum_res.status_code, 200)
            self.assertEqual(sum_res.json()["income_cents"], 0)

            tx_in = self.client.post(
                "/api/my-finance/transactions",
                json={
                    "kind": "income",
                    "amount": "2500.00",
                    "category": "Salary",
                    "description": "December payroll",
                    "occurred_on": "2026-12-01",
                },
            )
            self.assertEqual(tx_in.status_code, 201)

            tx_out = self.client.post(
                "/api/my-finance/transactions",
                json={
                    "kind": "expense",
                    "amount": "125.50",
                    "category": "Food",
                    "description": "Groceries",
                    "occurred_on": "2026-12-02",
                },
            )
            self.assertEqual(tx_out.status_code, 201)
            tx_out_id = tx_out.json()["id"]

            budget_put = self.client.put(
                "/api/my-finance/budgets/Food?month=2026-12",
                json={"amount": "400.00"},
            )
            self.assertEqual(budget_put.status_code, 200)

            sum_after = self.client.get("/api/my-finance/summary?month=2026-12").json()
            self.assertEqual(sum_after["income_cents"], 250000)
            self.assertEqual(sum_after["expense_cents"], 12550)
            self.assertEqual(sum_after["net_cents"], 237450)
            self.assertEqual(sum_after["budget_cents"], 40000)

            budgets = self.client.get("/api/my-finance/budgets?month=2026-12").json()["budgets"]
            self.assertEqual(len(budgets), 1)
            self.assertEqual(budgets[0]["spent_cents"], 12550)

            tx_list = self.client.get("/api/my-finance/transactions?month=2026-12").json()["transactions"]
            self.assertEqual(len(tx_list), 2)

            self.assertEqual(self.client.delete(f"/api/my-finance/transactions/{tx_out_id}").status_code, 200)
            self.assertEqual(self.client.delete("/api/my-finance/budgets/Food?month=2026-12").status_code, 200)

    def test_frontend_only_mount_and_unmount_and_startup_sync(self):
        from fastapi import FastAPI

        iso_app = FastAPI()
        iso_client = TestClient(iso_app)

        disk_pkg = self.apps_dir / "static-notes"
        (disk_pkg / "frontend").mkdir(parents=True)
        (disk_pkg / "perfient.yaml").write_text(
            "id: static-notes\nname: Static Notes\nversion: 1.0.0\nruntime: python:3.12\nentrypoints:\n  frontend: frontend/index.html\n",
            encoding="utf-8",
        )
        (disk_pkg / "permissions.yaml").write_text("{}\n", encoding="utf-8")
        (disk_pkg / "frontend" / "index.html").write_text("<html><body>Static App OK</body></html>", encoding="utf-8")

        # mount_installed_apps should sync disk apps into DB and mount frontend-only apps
        self.manager.mount_installed_apps(iso_app)
        res = iso_client.get("/apps/static-notes/")
        self.assertEqual(res.status_code, 200)
        self.assertIn("Static App OK", res.text)

        # Unmounting should remove /apps/static-notes/
        self.assertTrue(self.manager.unmount_app_routes("static-notes", iso_app))
        res_after = iso_client.get("/apps/static-notes/")
        self.assertEqual(res_after.status_code, 404)

    def test_reimport_reloads_backend_router(self):
        from fastapi import FastAPI

        iso_app = FastAPI()
        iso_client = TestClient(iso_app)
        self.manager._fastapi_app = iso_app

        src_dir = Path(self.temp_dir) / "reload-src"
        (src_dir / "backend").mkdir(parents=True)
        (src_dir / "perfient.yaml").write_text(
            "id: reload-app\nname: Reload App\nversion: 1.0.0\nruntime: python:3.12\nentrypoints:\n  backend: backend/router.py:router\n",
            encoding="utf-8",
        )
        (src_dir / "permissions.yaml").write_text("{}\n", encoding="utf-8")
        (src_dir / "backend" / "router.py").write_text(
            'from fastapi import APIRouter\nrouter = APIRouter(prefix="/api/reload-app")\n@router.get("/ver")\ndef ver(): return {"v": 1}\n',
            encoding="utf-8",
        )

        self.manager.import_package_from_directory(src_dir)
        self.manager.mount_app_routes("reload-app", iso_app)
        self.assertEqual(iso_client.get("/api/reload-app/ver").json()["v"], 1)

        # Update backend code and re-import
        (src_dir / "backend" / "router.py").write_text(
            'from fastapi import APIRouter\nrouter = APIRouter(prefix="/api/reload-app")\n@router.get("/ver")\ndef ver(): return {"v": 2}\n',
            encoding="utf-8",
        )
        self.manager.import_package_from_directory(src_dir)
        self.assertEqual(iso_client.get("/api/reload-app/ver").json()["v"], 2)

    def test_hub_custom_app_launch_and_extensions_frontend_metadata(self):
        repo_root = Path(__file__).resolve().parent.parent
        hub_js = (repo_root / "frontend" / "js" / "hub.js").read_text(encoding="utf-8")
        self.assertIn("function openCustomAppInTab(", hub_js)
        self.assertIn("window.openCustomAppInTab = openCustomAppInTab;", hub_js)
        self.assertIn("openAppByNameOrId(item.id, item);", hub_js)

        ext_res = self.client.get("/api/extensions")
        self.assertEqual(ext_res.status_code, 200)
        apps = ext_res.json().get("apps", [])
        my_fin = next((a for a in apps if a.get("id") == "my-finance"), None)
        self.assertIsNotNone(my_fin)
        self.assertTrue(my_fin.get("has_frontend"))
        self.assertEqual(my_fin.get("frontend_url"), "/apps/my-finance/")

    def test_kb_and_starter_template_valid(self):
        import subprocess
        repo_root = Path(__file__).resolve().parent.parent
        check_res = subprocess.run(
            [sys.executable, str(repo_root / "scripts" / "update_app_knowledge_base.py"), "--check"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(check_res.returncode, 0, msg=check_res.stdout + check_res.stderr)

        from routers.apps import STARTER_TEMPLATE_FILES
        tmpl_dir = Path(self.temp_dir) / "starter-template-scan"
        for rel_path, content in STARTER_TEMPLATE_FILES.items():
            dest = tmpl_dir / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")

        report = AppSecurityScanner.scan_package(tmpl_dir)
        self.assertTrue(report.passed, msg=f"Starter template hazards: {report.hazards}")
        self.assertEqual(report.score, 100)


if __name__ == "__main__":

    unittest.main()

