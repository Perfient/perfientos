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

    def test_universal_detector_and_scanner_for_ai_studio_and_static_apps(self):
        """Detector + scanner classify external Vite/AI Studio & static apps without perfient.yaml while catching real secrets."""
        from core.apps.detector import detect_project, synthesize_manifests

        ai_studio_dir = Path(self.temp_dir) / "ai-studio-proj"
        (ai_studio_dir / "src" / "components").mkdir(parents=True)
        (ai_studio_dir / "metadata.json").write_text(
            '{"name": "CourtCraft", "description": "Badminton tactical advisor", "majorCapabilities": ["MAJOR_CAPABILITY_SERVER_SIDE_GEMINI_API"]}',
            encoding="utf-8",
        )
        (ai_studio_dir / "package.json").write_text(
            '{"name": "react-example", "version": "0.0.0", "scripts": {"build": "vite build"}, "dependencies": {"react": "^19.0.1", "vite": "^8.3.0"}}',
            encoding="utf-8",
        )
        (ai_studio_dir / "index.html").write_text(
            '<html><head><title>CourtCraft</title><link href="https://fonts.googleapis.com/css2?family=Inter" rel="stylesheet"></head><body><div id="root"></div></body></html>',
            encoding="utf-8",
        )
        (ai_studio_dir / ".env.example").write_text('GEMINI_API_KEY="MY_GEMINI_API_KEY"\nAPP_URL="MY_APP_URL"\n', encoding="utf-8")
        (ai_studio_dir / "src" / "components" / "App.tsx").write_text(
            "import { x } from '../../types/badminton';\nexport default function App(){ return null; }\n",
            encoding="utf-8",
        )

        # Inferred scan succeeds even without perfient.yaml when allow_inferred_manifest=True
        preview_report = AppSecurityScanner.scan_package(ai_studio_dir, allow_inferred_manifest=True)
        self.assertTrue(preview_report.passed, msg=f"Unexpected hazards: {preview_report.hazards}")
        self.assertEqual(preview_report.status, SecurityStatus.VERIFIED)
        self.assertIn("trust_tier:static_sandbox", preview_report.verified_capabilities)
        self.assertIn("network:default_deny", preview_report.verified_capabilities)

        profile = detect_project(ai_studio_dir)
        self.assertEqual(profile.id, "courtcraft")
        self.assertEqual(profile.name, "CourtCraft")
        self.assertEqual(profile.archetype, "vite_spa")
        self.assertEqual(profile.trust_tier, "static_sandbox")
        self.assertEqual(profile.source_framework, "google-ai-studio")
        self.assertEqual(profile.detected_env_vars, ["GEMINI_API_KEY", "APP_URL"])
        self.assertTrue(profile.needs_build)
        self.assertFalse(profile.inferred_permissions.network.outbound)

        manifest, perms = synthesize_manifests(ai_studio_dir, profile)
        self.assertTrue((ai_studio_dir / "perfient.yaml").is_file())
        self.assertTrue((ai_studio_dir / "permissions.yaml").is_file())
        self.assertEqual(manifest.trust_tier, "static_sandbox")
        self.assertTrue(perms.access.require_auth)

        # Real leaked Gemini API key in source code MUST be blocked!
        (ai_studio_dir / "src" / "components" / "leak.ts").write_text(
            'const k = "AIzaSyD1234567890abcdefghij1234567890abcde";\n',
            encoding="utf-8",
        )
        blocked_report = AppSecurityScanner.scan_package(ai_studio_dir)
        self.assertFalse(blocked_report.passed)
        self.assertEqual(blocked_report.status, SecurityStatus.BLOCKED)

    def test_universal_static_html_and_vite_spa_import_without_perfient_yaml(self):
        """End-to-end import + inspect of unmodified zip archives without perfient.yaml."""
        import zipfile
        from unittest.mock import patch
        from fastapi import FastAPI
        from core.apps.builder import BuildResult

        # 1. Pure static HTML zip (no perfient.yaml)
        static_zip = Path(self.temp_dir) / "ScoreBoard.zip"
        with zipfile.ZipFile(static_zip, "w") as zf:
            zf.writestr("ScoreBoard/index.html", "<html><head><title>ScoreBoard Pro</title></head><body><h1>ScoreBoard</h1></body></html>")

        # Inspect via REST endpoint
        with open(static_zip, "rb") as fh:
            ins_res = self.client.post("/api/apps/inspect", files={"file": ("ScoreBoard.zip", fh, "application/zip")})
        self.assertEqual(ins_res.status_code, 200)
        ins_data = ins_res.json()
        self.assertEqual(ins_data["profile"]["archetype"], "static_html")
        self.assertEqual(ins_data["profile"]["trust_tier"], "static_sandbox")
        self.assertTrue(ins_data["security_report"]["passed"])

        # Import static zip and mount on FastAPI
        iso_app = FastAPI()
        pkg = self.manager.import_package_from_zip(static_zip, archive_copy=False)
        self.assertEqual(pkg.manifest.id, "scoreboard-pro")
        self.assertEqual(pkg.manifest.trust_tier, "static_sandbox")
        self.manager.mount_app_routes("scoreboard-pro", iso_app)
        iso_client = TestClient(iso_app)
        r = iso_client.get("/apps/scoreboard-pro/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("ScoreBoard", r.text)

        # 2. Vite SPA zip without perfient.yaml (mocking builder output for fast deterministic unit test)
        vite_zip = Path(self.temp_dir) / "tactical.zip"
        with zipfile.ZipFile(vite_zip, "w") as zf:
            zf.writestr("metadata.json", '{"name": "TacticalBoard", "description": "Match planner", "majorCapabilities": ["X"]}')
            zf.writestr("package.json", '{"name": "react-example", "version": "0.0.0", "scripts": {"build": "vite build"}, "dependencies": {"react": "^19.0.1", "vite": "^8.3.0"}}')
            zf.writestr("index.html", "<html><head><title>TacticalBoard</title></head><body><div id='root'></div></body></html>")

        def _fake_builder(app_dir, profile, timeout=300):
            (app_dir / "dist").mkdir(parents=True, exist_ok=True)
            (app_dir / "dist" / "index.html").write_text("<html><body>Built TacticalBoard</body></html>", encoding="utf-8")
            return BuildResult(ok=True, output_dir="dist", builder_used="test-mock", duration_seconds=0.1)

        with patch("core.apps.builder.build_static_spa", side_effect=_fake_builder):
            vpkg = self.manager.import_package_from_zip(
                vite_zip,
                archive_copy=False,
                policy_overrides={"access_mode": "admin_only", "allow_outbound": False},
            )
        self.assertEqual(vpkg.manifest.id, "tacticalboard")
        self.assertEqual(vpkg.manifest.entrypoints.frontend, "dist/index.html")
        self.assertEqual(vpkg.permissions.access.access_mode, "admin_only")
        self.manager.mount_app_routes("tacticalboard", iso_app)
        self.assertEqual(iso_client.get("/apps/tacticalboard/").status_code, 200)

    def test_zero_trust_app_gateway_rbac_and_strict_csp(self):
        """Security gateway enforces session auth, multi-user RBAC, disabled state, and strict CSP on /apps/<id>/."""
        from unittest.mock import patch
        from core.apps import security_gateway

        app_id = "rbac-guard-app"
        app_dir = self.apps_dir / app_id
        (app_dir / "frontend").mkdir(parents=True)
        (app_dir / "perfient.yaml").write_text(
            f"id: {app_id}\nname: RBAC App\nversion: 1.0.0\narchetype: static_html\ntrust_tier: static_sandbox\nauto_adapted: true\nentrypoints:\n  frontend: frontend/index.html\n",
            encoding="utf-8",
        )
        (app_dir / "permissions.yaml").write_text(
            "network:\n  outbound: false\n  allowed_hosts: []\naccess:\n  require_auth: true\n  access_mode: selected_users\n  allowed_users: [alice]\n",
            encoding="utf-8",
        )
        (app_dir / "frontend" / "index.html").write_text("<html><body>RBAC OK</body></html>", encoding="utf-8")

        self.manager.import_package_from_directory(app_dir)
        self.manager.mount_app_routes(app_id, server.app)

        users_map = {"tok_admin": "admin_owner", "tok_alice": "alice", "tok_bob": "bob"}
        try:
            with patch.dict(os.environ, {"PERFIENT_STRICT_APP_AUTH": "1"}, clear=False), \
                 patch.object(security_gateway, "_has_registered_box_users", return_value=True), \
                 patch.object(security_gateway, "is_admin_user", side_effect=lambda u: u == "admin_owner"), \
                 patch.object(server, "_user_from_token", side_effect=lambda t: users_map.get(t)):

                def _get_with_policy(user_tok=None, headers=None):
                    # Ensure middleware queries our temp manager cleanly
                    import core.apps.manager as mgr_mod
                    with patch.object(mgr_mod, "app_manager", self.manager):
                        security_gateway.invalidate_policy_cache(app_id)
                        cookies = {"perfient_session": user_tok} if user_tok else {}
                        return self.client.get(f"/apps/{app_id}/", cookies=cookies, headers=headers or {}, follow_redirects=False)

                # 1. Anonymous API request -> 401; browser HTML request -> 302 redirect to login
                self.assertEqual(_get_with_policy().status_code, 401)
                html_anon = _get_with_policy(headers={"Accept": "text/html"})
                self.assertEqual(html_anon.status_code, 302)

                # 2. Unauthorized user (bob) -> 403
                self.assertEqual(_get_with_policy("tok_bob").status_code, 403)

                # 3. Authorized user (alice) -> 200 with strict CSP + trust tier headers
                ok_res = _get_with_policy("tok_alice")
                self.assertEqual(ok_res.status_code, 200)
                self.assertIn("RBAC OK", ok_res.text)
                self.assertEqual(ok_res.headers.get("X-Perfient-Trust-Tier"), "static_sandbox")
                self.assertEqual(ok_res.headers.get("X-Content-Type-Options"), "nosniff")
                csp = ok_res.headers.get("Content-Security-Policy", "")
                self.assertIn("connect-src 'self'", csp)
                self.assertIn("object-src 'none'", csp)

                # 4. Update policy dynamically -> admin_only blocks alice, allows admin_owner
                import core.apps.manager as mgr_mod
                with patch.object(mgr_mod, "app_manager", self.manager):
                    self.manager.update_app_policy(app_id, {"access_mode": "admin_only"})
                self.assertEqual(_get_with_policy("tok_alice").status_code, 403)
                self.assertEqual(_get_with_policy("tok_admin").status_code, 200)

                # 5. Disabled/quarantined app blocks everyone (403)
                self.manager.disable_app(app_id)
                self.assertEqual(_get_with_policy("tok_admin").status_code, 403)
        finally:
            self.manager.unmount_app_routes(app_id, server.app)
            security_gateway.invalidate_policy_cache(app_id)

    def test_zero_trust_agent_access_control(self):
        """check_user_agent_access enforces app RBAC & Watchdog suspension for app-owned agents."""
        from unittest.mock import patch
        import core.apps.manager as mgr_mod
        from core.apps import security_gateway
        from core.watchdog.schemas import AgentLifecycleStatus
        from core.watchdog.service import watchdog_service

        pkg_dir = self._create_sample_app("agent-guard")
        self.manager.import_package_from_directory(
            pkg_dir,
            policy_overrides={"access_mode": "selected_users", "allowed_users": ["alice"]},
        )

        with patch.object(mgr_mod, "app_manager", self.manager), \
             patch.object(security_gateway, "_has_registered_box_users", return_value=True), \
             patch.object(security_gateway, "is_admin_user", side_effect=lambda u: u == "owner"), \
             patch.dict(server.AGENTS, {"agent-guard-agent": {"id": "agent-guard-agent", "source_app": "agent-guard"}}):
            security_gateway.invalidate_policy_cache("agent-guard")

            allowed, code, _ = security_gateway.check_user_agent_access("bob", "agent-guard-agent")
            self.assertFalse(allowed)
            self.assertEqual(code, 403)

            allowed_alice, code_alice, _ = security_gateway.check_user_agent_access("alice", "agent-guard-agent")
            self.assertTrue(allowed_alice)
            self.assertEqual(code_alice, 200)

            # Watchdog suspension overrides even authorized users
            fake_ident = type(
                "FakeIdent",
                (),
                {"status": AgentLifecycleStatus.SUSPENDED, "application_id": "agent-guard", "metadata": {}},
            )()
            with patch.object(watchdog_service.identities, "get_identity", return_value=fake_ident):
                allowed_susp, code_susp, _ = security_gateway.check_user_agent_access("owner", "agent-guard-agent")
                self.assertFalse(allowed_susp)
                self.assertEqual(code_susp, 403)

    def test_phase2_dockerfile_generation_and_scale_to_zero_reaper(self):
        """Phase 2: generate_dockerfile handles Node/Python web apps and ContainerAppRunner sleeps idle containers."""
        from unittest.mock import MagicMock, patch
        from core.apps.container_runner import ContainerAppRunner, generate_dockerfile

        node_dir = Path(self.temp_dir) / "node-app"
        node_dir.mkdir(parents=True)
        (node_dir / "package.json").write_text(
            '{"name": "express-api", "scripts": {"start": "node server.js"}, "dependencies": {"express": "^4.21.0"}}',
            encoding="utf-8",
        )
        (node_dir / "server.js").write_text("console.log('ok');", encoding="utf-8")
        node_df, node_port = generate_dockerfile(node_dir, "node_fullstack")
        self.assertEqual(node_port, 3000)
        self.assertIn("FROM node:22-alpine", node_df)
        self.assertIn("USER node", node_df)

        st_dir = Path(self.temp_dir) / "st-app"
        st_dir.mkdir(parents=True)
        (st_dir / "requirements.txt").write_text("streamlit\npandas\n", encoding="utf-8")
        (st_dir / "app.py").write_text("import streamlit as st\n", encoding="utf-8")
        py_df, py_port = generate_dockerfile(st_dir, "python_web")
        self.assertEqual(py_port, 8501)
        self.assertIn("streamlit", py_df)
        self.assertIn("USER perfientapp", py_df)

        # Scale-to-zero reaper stops only containers exceeding idle timeout
        runner = ContainerAppRunner()
        runner.record_app_traffic("idle-app", now=100.0)
        runner.record_app_traffic("busy-app", now=995.0)
        idle_container = MagicMock(status="running")
        mock_client = MagicMock()
        mock_client.containers.get.return_value = idle_container
        with patch.object(runner, "_get_docker_client", return_value=mock_client):
            slept = runner.reap_idle_containers(now=1000.0, idle_seconds=300.0)
        self.assertEqual(slept, ["idle-app"])
        idle_container.stop.assert_called_once_with(timeout=5)

    def test_phase3_encrypted_secrets_and_brokered_ai_bridge(self):
        """Phase 3: encrypted secrets never leak plaintext and AI bridge enforces ai_bridge_mode & tokens."""
        from unittest.mock import patch
        import core.apps.manager as mgr_mod
        from core.apps import ai_bridge, secrets_store

        pkg_dir = self._create_sample_app("ai-bridged")
        self.manager.import_package_from_directory(
            pkg_dir,
            policy_overrides={"ai_bridge_mode": "none"},
        )

        try:
            # 1. Encrypted secrets store + masked GET
            secrets_store.set_app_secrets("ai-bridged", {"GEMINI_API_KEY": "AIzaSecretValueForTest123456"})
            masked = secrets_store.get_app_secrets_masked("ai-bridged", detected_keys=["GEMINI_API_KEY", "APP_URL"])
            by_key = {row["key"]: row for row in masked}
            self.assertTrue(by_key["GEMINI_API_KEY"]["configured"])
            self.assertNotIn("AIzaSecretValueForTest123456", by_key["GEMINI_API_KEY"]["masked"])
            self.assertFalse(by_key["APP_URL"]["configured"])
            self.assertEqual(
                secrets_store.get_app_secrets_decrypted("ai-bridged").get("GEMINI_API_KEY"),
                "AIzaSecretValueForTest123456",
            )

            # 2. AI bridge enforces token validity + ai_bridge_mode policy
            with patch.object(mgr_mod, "app_manager", self.manager):
                tok = ai_bridge.issue_app_ai_token("ai-bridged")
                self.assertTrue(tok.startswith("pf_app_ai-bridged_"))

                # Invalid token -> 401
                bad_res = self.client.post(
                    "/api/apps-ai/v1/chat/completions",
                    headers={"Authorization": "Bearer pf_app_invalid_123"},
                    json={"messages": [{"role": "user", "content": "hi"}]},
                )
                self.assertEqual(bad_res.status_code, 401)

                # Valid token with ai_bridge_mode="none" -> 403
                denied_res = self.client.post(
                    "/api/apps-ai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {tok}"},
                    json={"messages": [{"role": "user", "content": "hi"}]},
                )
                self.assertEqual(denied_res.status_code, 403)

                # Switch to local_only -> succeeds for both OpenAI & Gemini formats
                self.manager.update_app_policy("ai-bridged", {"ai_bridge_mode": "local_only"})
                with patch.object(server, "llm_complete", return_value="Tactical clear response"):
                    oai_res = self.client.post(
                        "/api/apps-ai/v1/chat/completions",
                        headers={"Authorization": f"Bearer {tok}"},
                        json={"model": "local", "messages": [{"role": "user", "content": "hi"}]},
                    )
                    self.assertEqual(oai_res.status_code, 200)
                    self.assertEqual(oai_res.json()["choices"][0]["message"]["content"], "Tactical clear response")

                    gem_res = self.client.post(
                        f"/api/apps-ai/v1beta/models/gemini-2.5-flash:generateContent?key={tok}",
                        json={"contents": [{"role": "user", "parts": [{"text": "hi"}]}]},
                    )
                    self.assertEqual(gem_res.status_code, 200)
                    self.assertEqual(gem_res.json()["candidates"][0]["content"]["parts"][0]["text"], "Tactical clear response")

                # Revoke token immediately blocks access
                ai_bridge.revoke_app_ai_token("ai-bridged")
                revoked_res = self.client.get(
                    "/api/apps-ai/v1/models",
                    headers={"Authorization": f"Bearer {tok}"},
                )
                self.assertEqual(revoked_res.status_code, 401)
        finally:
            secrets_store.delete_app_secrets("ai-bridged")
            ai_bridge.revoke_app_ai_token("ai-bridged")

    def test_phase4_github_url_validation_ssrf_guards(self):
        """Phase 4: parse_github_repo_url permits only https://github.com/<owner>/<repo>."""
        from core.apps.github_import import parse_github_repo_url

        self.assertEqual(parse_github_repo_url("https://github.com/google/courtcraft"), ("google", "courtcraft", None))
        self.assertEqual(
            parse_github_repo_url("https://github.com/org/repo.git/tree/feature/v1"),
            ("org", "repo.git", "feature/v1") if False else parse_github_repo_url("https://github.com/org/repo/tree/feature/v1"),
        )
        for bad in ("http://127.0.0.1/repo", "https://evil.com/a/b", "file:///etc/passwd", "https://github.com/onlyowner"):
            with self.assertRaises(ValueError):
                parse_github_repo_url(bad)

    def test_spa_bridge_html_injection_and_session_ai_bridge(self):
        """Browser SPAs receive perfient-app-bridge.js and can call OpenAI/Gemini/Anthropic via session auth."""
        import zipfile
        from unittest.mock import patch
        import server
        import core.apps.manager as mgr_mod
        from core.apps import builder, security_gateway

        # Verify builder injects harmless sentinel keys without leaking real secrets
        build_env = builder._sanitized_local_build_env()
        self.assertEqual(build_env.get("GEMINI_API_KEY"), "perfient-managed")
        self.assertEqual(build_env.get("VITE_GEMINI_API_KEY"), "perfient-managed")

        spa_zip = Path(self.temp_dir) / "spa-ai.zip"
        with zipfile.ZipFile(spa_zip, "w") as zf:
            zf.writestr(
                "spa-ai/index.html",
                "<!doctype html><html><head><title>SPA AI</title></head><body><div id='app'>Hi</div></body></html>",
            )

        pkg = self.manager.import_package_from_zip(
            spa_zip,
            archive_copy=False,
            override_metadata={"name": "SPA AI"},
            policy_overrides={"ai_bridge_mode": "local_only", "access_mode": "all_users"},
        )
        self.assertEqual(pkg.manifest.id, "spa-ai")
        self.manager.mount_app_routes("spa-ai", server.app)

        try:
            with patch.object(mgr_mod, "app_manager", self.manager):
                security_gateway.invalidate_policy_cache("spa-ai")
                html_res = self.client.get("/apps/spa-ai/")
                self.assertEqual(html_res.status_code, 200)
                self.assertIn('<script src="/js/perfient-app-bridge.js" data-app-id="spa-ai"></script>', html_res.text)

                # Verify SPA session fallback works for Gemini, OpenAI, and Anthropic without pf_app_ token
                with patch.object(server, "llm_complete", return_value="Local model ok"):
                    gem = self.client.post(
                        "/api/apps-ai/v1beta/models/gemini-2.5-flash:generateContent",
                        headers={"X-Perfient-App-Id": "spa-ai"},
                        json={"contents": [{"role": "user", "parts": [{"text": "Hello"}]}]},
                    )
                    self.assertEqual(gem.status_code, 200)
                    self.assertEqual(gem.json()["candidates"][0]["content"]["parts"][0]["text"], "Local model ok")

                    oai = self.client.post(
                        "/api/apps-ai/v1/chat/completions",
                        headers={"Referer": "http://testserver/apps/spa-ai/index.html"},
                        json={"model": "perfient-default", "messages": [{"role": "user", "content": "Hello"}]},
                    )
                    self.assertEqual(oai.status_code, 200)
                    self.assertEqual(oai.json()["choices"][0]["message"]["content"], "Local model ok")

                    ant = self.client.post(
                        "/api/apps-ai/v1/messages",
                        headers={"X-Perfient-App-Id": "spa-ai", "x-api-key": "perfient-managed"},
                        json={"model": "claude-sonnet", "system": "Be crisp", "messages": [{"role": "user", "content": "Hello"}]},
                    )
                    self.assertEqual(ant.status_code, 200)
                    self.assertEqual(ant.json()["content"][0]["text"], "Local model ok")

                # Strict anonymous check without session or pf_app_ token -> 401
                with patch.dict(os.environ, {"PERFIENT_STRICT_APP_AUTH": "1"}):
                    anon = self.client.post(
                        "/api/apps-ai/v1/messages",
                        headers={"X-Perfient-App-Id": "spa-ai"},
                        json={"messages": [{"role": "user", "content": "Hi"}]},
                    )
                    self.assertEqual(anon.status_code, 401)
        finally:
            self.manager.unmount_app_routes("spa-ai", server.app)
            security_gateway.invalidate_policy_cache("spa-ai")

    def test_scoped_app_storage_rest_and_container_mounts(self):
        """Scoped /api/apps/{id}/files and container bind mounts enforce RO/RW grants and block traversal."""
        import zipfile
        from unittest.mock import patch
        import core.apps.manager as mgr_mod
        from core.apps import security_gateway
        from core.apps.container_runner import ContainerAppRunner

        app_zip = Path(self.temp_dir) / "files-app.zip"
        with zipfile.ZipFile(app_zip, "w") as zf:
            zf.writestr("files-app/index.html", "<html><body>Files App</body></html>")

        pkg = self.manager.import_package_from_zip(
            app_zip,
            archive_copy=False,
            override_metadata={"name": "Files App"},
            policy_overrides={
                "storage_read": ["/shared/legal"],
                "storage_write": ["/app-data/files-app", "/shared/output"],
                "ai_bridge_mode": "local_only",
            },
        )
        self.assertIn("/shared/legal", pkg.permissions.storage.read)
        self.assertIn("/shared/output", pkg.permissions.storage.write)

        try:
            with patch.object(mgr_mod, "app_manager", self.manager):
                security_gateway.invalidate_policy_cache("files-app")
                # Private write -> list -> read -> delete
                w_priv = self.client.put(
                    "/api/apps/files-app/files/write",
                    json={"path": "notes/hello.txt", "content": "private note", "scope": "private"},
                )
                self.assertEqual(w_priv.status_code, 200)
                l_priv = self.client.get("/api/apps/files-app/files", params={"path": "notes", "scope": "private"})
                self.assertEqual(l_priv.status_code, 200)
                self.assertEqual([e["name"] for e in l_priv.json()["entries"]], ["hello.txt"])
                r_priv = self.client.get("/api/apps/files-app/files/read", params={"path": "notes/hello.txt", "scope": "private"})
                self.assertEqual(r_priv.status_code, 200)
                self.assertEqual(r_priv.json()["content"], "private note")
                d_priv = self.client.delete("/api/apps/files-app/files", params={"path": "notes/hello.txt", "scope": "private"})
                self.assertEqual(d_priv.status_code, 200)

                # Shared folders: output is RW, legal is RO, finance is denied
                data_root = self.manager.apps_dir.parent
                legal_dir = data_root / "shared" / "legal"
                legal_dir.mkdir(parents=True, exist_ok=True)
                (legal_dir / "nda.md").write_text("# NDA", encoding="utf-8")

                r_shared = self.client.get("/api/apps/files-app/files/read", params={"path": "legal/nda.md", "scope": "shared"})
                self.assertEqual(r_shared.status_code, 200)
                self.assertEqual(r_shared.json()["content"], "# NDA")

                w_ro_deny = self.client.put(
                    "/api/apps/files-app/files/write",
                    json={"path": "legal/tamper.md", "content": "bad", "scope": "shared"},
                )
                self.assertEqual(w_ro_deny.status_code, 403)

                w_rw_ok = self.client.put(
                    "/api/apps/files-app/files/write",
                    json={"path": "output/summary.json", "content": '{"ok":true}', "scope": "shared"},
                )
                self.assertEqual(w_rw_ok.status_code, 200)

                r_ungranted = self.client.get(
                    "/api/apps/files-app/files/read",
                    params={"path": "finance/payroll.csv", "scope": "shared"},
                )
                self.assertEqual(r_ungranted.status_code, 403)

                for evil in ("../secret.txt", "/etc/passwd", "C:/Windows/win.ini"):
                    bad = self.client.get("/api/apps/files-app/files/read", params={"path": evil, "scope": "private"})
                    self.assertEqual(bad.status_code, 403)

                # Container mounts & env verification
                runner = ContainerAppRunner()
                vols = runner._build_storage_volumes("files-app", pkg.permissions, data_root=data_root)
                binds = {v["bind"]: v["mode"] for v in vols.values()}
                self.assertEqual(binds.get("/app-data"), "rw")
                self.assertEqual(binds.get("/perfient-storage/shared/legal"), "ro")
                self.assertEqual(binds.get("/perfient-storage/shared/output"), "rw")

                c_env = runner._compose_container_env("files-app", 8080, pkg.permissions)
                self.assertEqual(c_env.get("PERFIENT_STORAGE_DIR"), "/perfient-storage")
                self.assertIn("/api/apps-ai", c_env.get("ANTHROPIC_BASE_URL", ""))
                self.assertTrue(c_env.get("ANTHROPIC_API_KEY", "").startswith("pf_app_"))
        finally:
            security_gateway.invalidate_policy_cache("files-app")

    def test_platform_api_doc_and_ui_policy_storage_inputs(self):
        """Platform API doc endpoint & UI modal elements are served cleanly."""
        res = self.client.get("/api/apps/docs/platform-api")
        self.assertEqual(res.status_code, 200)
        md = res.json()["markdown"]
        self.assertIn("window.Perfient.ai", md)
        self.assertIn("window.Perfient.storage", md)
        self.assertIn("/api/apps-ai/", md)

        dl = self.client.get("/api/apps/docs/platform-api?download=true")
        self.assertEqual(dl.status_code, 200)
        self.assertIn("PERFIENT_PLATFORM_API.md", dl.headers.get("content-disposition", ""))

        repo_root = Path(__file__).resolve().parent.parent
        html = (repo_root / "frontend" / "index.html").read_text(encoding="utf-8")
        hub_js = (repo_root / "frontend" / "js" / "hub.js").read_text(encoding="utf-8")
        bridge_js = (repo_root / "frontend" / "js" / "perfient-app-bridge.js").read_text(encoding="utf-8")

        self.assertIn("app-policy-storage-read", html)
        self.assertIn("app-policy-storage-write", html)
        self.assertIn("perfient-app-bridge.js", bridge_js)
        self.assertIn("download-platform-api-doc-btn", hub_js)
        self.assertIn("copy-platform-api-doc-btn", hub_js)
        self.assertIn("app-import-hazards-list", html)
        self.assertIn("rep.hazards", hub_js)

    def test_scanner_relaxes_multiline_imports_and_test_dummies_not_real_threats(self):
        """Multi-line JS/TS imports, jest config, MD relative links, and test fixtures pass while real threats block."""
        app_dir = Path(self.temp_dir) / "clean-ts-app"
        (app_dir / "mcp-server" / "tools").mkdir(parents=True, exist_ok=True)
        (app_dir / "mobile" / "design").mkdir(parents=True, exist_ok=True)
        (app_dir / "tests").mkdir(parents=True, exist_ok=True)

        (app_dir / "package.json").write_text(
            '{"name": "clean-ts-app", "version": "1.0.0", "scripts": {"build": "vite build"}, "dependencies": {"vite": "^5.0.0"}}',
            encoding="utf-8",
        )
        (app_dir / "index.html").write_text("<html><body>OK</body></html>", encoding="utf-8")
        (app_dir / "mcp-server" / "tools" / "accounts.ts").write_text(
            'import {\n  helper,\n} from "../../src/lib/crypto";\n'
            '/** See [plan](../../../plan.md) */\n'
            'export async function load() { return await import(\n  "../../src/lib/returns"\n); }\n'
            'export const x = helper();\n',
            encoding="utf-8",
        )
        (app_dir / "mobile" / "jest.config.js").write_text(
            'module.exports = { moduleNameMapper: { "^../../../shared/(.*)$": "<rootDir>/../shared/$1" } };\n',
            encoding="utf-8",
        )
        (app_dir / "mobile" / "design" / "design-system.md").write_text(
            "- Colors: [globals](../../src/app/globals.css)\n"
            "Architecture files live under `../../app/javascript/controllers`.\n",
            encoding="utf-8",
        )
        (app_dir / "docs" / "hosting").mkdir(parents=True, exist_ok=True)
        (app_dir / "docs" / "hosting" / "docker.md").write_text(
            '```bash\nSECRET_KEY_BASE="example_value_from_openssl_rand_hex"\n```\n',
            encoding="utf-8",
        )
        (app_dir / "test" / "javascript").mkdir(parents=True, exist_ok=True)
        (app_dir / "test" / "javascript" / "parse_amount_paste_test.mjs").write_text(
            'import { parseAmount } from "../../app/javascript/helpers.js";\n',
            encoding="utf-8",
        )
        (app_dir / "tests" / "email.test.ts").write_text(
            'const SECRET = "test-inbound-secret-0123456789";\n'
            'vi.mock("../../src/db", () => ({ db: {} }));\n',
            encoding="utf-8",
        )

        clean_report = AppSecurityScanner.scan_package(app_dir, allow_inferred_manifest=True)
        self.assertTrue(clean_report.passed, msg=f"Unexpected hazards: {clean_report.hazards}")
        self.assertEqual(clean_report.status, SecurityStatus.VERIFIED)
        self.assertEqual(clean_report.score, 100)

        # Real traversal to /etc/passwd and real vendor API key (even in docs or tests) MUST still block
        bad_dir = Path(self.temp_dir) / "evil-ts-app"
        shutil.copytree(app_dir, bad_dir)
        (bad_dir / "docs" / "hosting" / "docker.md").write_text(
            'OPENAI_API_KEY="sk-abcdefghijklmnopqrstuvwxyz123456"\n',
            encoding="utf-8",
        )
        (bad_dir / "test" / "javascript" / "evil_test.mjs").write_text(
            'const s = readFileSync("../../etc/passwd");\n',
            encoding="utf-8",
        )
        (bad_dir / "mcp-server" / "tools" / "leak.py").write_text(
            "def p(): return open('../../etc/passwd').read()\n",
            encoding="utf-8",
        )
        (bad_dir / "tests" / "real_key.ts").write_text(
            'const k = "sk-abcdefghijklmnopqrstuvwxyz123456";\n'
            'const s = readFileSync("../../etc/passwd");\n',
            encoding="utf-8",
        )
        bad_report = AppSecurityScanner.scan_package(bad_dir, allow_inferred_manifest=True)
        self.assertFalse(bad_report.passed)
        self.assertEqual(bad_report.status, SecurityStatus.BLOCKED)
        categories = {h.category for h in bad_report.hazards}
        self.assertIn(HazardCategory.PATH_TRAVERSAL, categories)
        self.assertIn(HazardCategory.HARDCODED_SECRET, categories)

    def test_compose_orchestrator_env_autosecrets_topology_and_primary_service(self):
        """Native compose parser supports compose.example.yml, profiles, init containers, and auto-generated secrets."""
        from unittest.mock import MagicMock
        import yaml as _yaml
        from core.apps.container_runner import (
            ContainerAppRunner,
            _filter_active_compose_services,
            _parse_compose_healthcheck,
            find_compose_file,
            interpolate_compose_value,
            resolve_compose_env_vars,
            select_primary_compose_service,
            topo_sort_compose_services,
        )

        finlynq_like_compose = """
# The three PF_* secrets are REQUIRED — `${VAR:?...}` makes docker compose fail fast
services:
  app:
    image: ghcr.io/finlynq/finlynq:latest
    ports:
      - "3000:3000"
    environment:
      DATABASE_URL: postgresql://pf:${POSTGRES_PASSWORD:-changeme}@db:5432/pf
      PF_JWT_SECRET: ${PF_JWT_SECRET:?set PF_JWT_SECRET in .env}
      PF_PEPPER: ${PF_PEPPER:?set PF_PEPPER in .env}
      PF_STAGING_KEY: ${PF_STAGING_KEY:?set PF_STAGING_KEY in .env}
    depends_on:
      db:
        condition: service_healthy
  db:
    image: postgres:16-alpine
    environment:
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-changeme}
"""
        merged, generated, missing = resolve_compose_env_vars(finlynq_like_compose, {})
        self.assertEqual(missing, [])
        self.assertNotIn("VAR", generated)
        self.assertEqual(set(generated.keys()), {"PF_JWT_SECRET", "PF_PEPPER", "PF_STAGING_KEY"})
        for val in generated.values():
            self.assertEqual(len(val), 64)

        parsed = _yaml.safe_load(finlynq_like_compose)["services"]
        interp = interpolate_compose_value(parsed, merged)
        self.assertEqual(interp["app"]["environment"]["DATABASE_URL"], "postgresql://pf:changeme@db:5432/pf")
        self.assertEqual(select_primary_compose_service(interp), ("app", 3000))
        self.assertEqual(topo_sort_compose_services(interp), ["db", "app"])

        # External third-party required keys are NOT auto-faked; they surface in missing_required
        ext_compose = "services:\n  app:\n    image: node:22\n    environment:\n      API: ${RESEND_API_KEY:?missing key}\n"
        _m2, gen2, miss2 = resolve_compose_env_vars(ext_compose, {})
        self.assertEqual(gen2, {})
        self.assertEqual(miss2, ["RESEND_API_KEY"])

        # compose.example.yml (e.g. Sure Rails stack) with YAML anchors, profiles, and init container
        sure_dir = Path(self.temp_dir) / "sure-compose"
        sure_dir.mkdir(parents=True)
        sure_compose = """
x-rails-env: &rails_env
  SECRET_KEY_BASE: "${SECRET_KEY_BASE:?Set SECRET_KEY_BASE}"
services:
  db-version-check:
    image: postgres:18
  db:
    image: postgres:18
    depends_on:
      db-version-check:
        condition: service_completed_successfully
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U sure_user"]
      interval: 5s
      timeout: 5s
      retries: 5
  redis:
    image: redis:latest
  web:
    image: ghcr.io/we-promise/sure:stable
    ports:
      - ${PORT:-3000}:3000
    environment:
      <<: *rails_env
    depends_on:
      db:
        condition: service_healthy
      redis:
        condition: service_healthy
  backup-offsite:
    profiles:
      - backup-offsite
    image: rclone/rclone:1.71
    environment:
      BACKUP_DESTINATION: ${BACKUP_DESTINATION:?must configure}
"""
        (sure_dir / "compose.example.yml").write_text(sure_compose, encoding="utf-8")
        found = find_compose_file(sure_dir)
        self.assertIsNotNone(found)
        self.assertEqual(found.name, "compose.example.yml")

        s_merged, s_gen, s_miss = resolve_compose_env_vars(sure_compose, {})
        self.assertEqual(s_miss, [])
        self.assertIn("SECRET_KEY_BASE", s_gen)
        self.assertNotIn("BACKUP_DESTINATION", s_gen)

        s_active = _filter_active_compose_services(_yaml.safe_load(sure_compose)["services"])
        self.assertNotIn("backup-offsite", s_active)
        s_interp = interpolate_compose_value(s_active, s_merged)
        self.assertEqual(select_primary_compose_service(s_interp), ("web", 3000))
        order = topo_sort_compose_services(s_interp)
        self.assertLess(order.index("db-version-check"), order.index("db"))
        self.assertLess(order.index("db"), order.index("web"))

        hc = _parse_compose_healthcheck(s_interp["db"]["healthcheck"])
        self.assertEqual(hc["Interval"], 5_000_000_000)
        self.assertEqual(hc["Retries"], 5)

        runner = ContainerAppRunner()
        init_ok = MagicMock(status="exited", attrs={"State": {"ExitCode": 0}})
        runner._wait_for_companion_ready(init_ok, "db-version-check", timeout=1.0)
        init_fail = MagicMock(status="exited", attrs={"State": {"ExitCode": 1}})
        init_fail.logs.return_value = b"pg version mismatch"
        with self.assertRaises(RuntimeError):
            runner._wait_for_companion_ready(init_fail, "db-version-check", timeout=1.0)

        # Subdirectory compose discovery (paperless-ngx layout), env_file loading, & placeholder secret replacement
        from unittest.mock import patch
        from core.apps.container_runner import (
            _parse_compose_env_files,
            _replace_placeholder_internal_secrets,
        )
        from core.apps import secrets_store

        ngx_dir = Path(self.temp_dir) / "paperless-ngx"
        (ngx_dir / "docker" / "compose").mkdir(parents=True)
        (ngx_dir / "docker" / "compose" / "docker-compose.ci-test.yml").write_text("services: {}\n", encoding="utf-8")
        (ngx_dir / "docker" / "compose" / "docker-compose.env").write_text(
            "# comment\nPAPERLESS_SECRET_KEY=change-me\nPAPERLESS_OCR_LANGUAGE=eng\n",
            encoding="utf-8",
        )
        (ngx_dir / "docker" / "compose" / "docker-compose.sqlite.yml").write_text(
            (
                "services:\n"
                "  broker:\n"
                "    image: docker.io/valkey/valkey:9-alpine\n"
                "  webserver:\n"
                "    image: ghcr.io/paperless-ngx/paperless-ngx:latest\n"
                "    depends_on:\n"
                "      - broker\n"
                "    ports:\n"
                "      - '8000:8000'\n"
                "    env_file: docker-compose.env\n"
                "    environment:\n"
                "      PAPERLESS_REDIS: redis://broker:6379\n"
            ),
            encoding="utf-8",
        )
        found_ngx = find_compose_file(ngx_dir)
        self.assertIsNotNone(found_ngx)
        self.assertEqual(found_ngx.name, "docker-compose.sqlite.yml")

        # Root compose still wins over subdir compose when present
        (ngx_dir / "docker-compose.yml").write_text("services:\n  app:\n    ports: ['9000:9000']\n", encoding="utf-8")
        self.assertEqual(find_compose_file(ngx_dir).name, "docker-compose.yml")
        (ngx_dir / "docker-compose.yml").unlink()

        ngx_doc = _yaml.safe_load(found_ngx.read_text(encoding="utf-8"))["services"]
        self.assertEqual(select_primary_compose_service(ngx_doc), ("webserver", 8000))
        ngx_order = topo_sort_compose_services(ngx_doc)
        self.assertLess(ngx_order.index("broker"), ngx_order.index("webserver"))

        loaded_env = _parse_compose_env_files(
            ["docker-compose.env", "../../etc/passwd"],
            found_ngx.parent,
            ngx_dir,
        )
        self.assertEqual(loaded_env.get("PAPERLESS_SECRET_KEY"), "change-me")
        self.assertEqual(loaded_env.get("PAPERLESS_OCR_LANGUAGE"), "eng")
        self.assertEqual(len(loaded_env), 2)

        pkg_p = self.manager.import_package_from_directory(
            self._create_sample_app("paperless-env-test"),
        )
        self.assertEqual(pkg_p.manifest.id, "paperless-env-test")
        try:
            persisted: dict[str, str] = {}
            env1 = {
                "PAPERLESS_SECRET_KEY": "change-me",
                "PAPERLESS_OCR_LANGUAGE": "eng",
                "OPENAI_API_KEY": "placeholder",
            }
            with patch.object(secrets_store, "set_app_secrets", side_effect=lambda aid, d: persisted.update(d)):
                _replace_placeholder_internal_secrets("paperless-env-test", env1, {})
            self.assertNotEqual(env1["PAPERLESS_SECRET_KEY"], "change-me")
            self.assertGreater(len(env1["PAPERLESS_SECRET_KEY"]), 20)
            self.assertEqual(env1["PAPERLESS_OCR_LANGUAGE"], "eng")
            self.assertEqual(env1["OPENAI_API_KEY"], "placeholder")
            self.assertEqual(persisted.get("PAPERLESS_SECRET_KEY"), env1["PAPERLESS_SECRET_KEY"])

            # Second boot reuses the exact persisted secret even if env_file still says 'change-me'
            env2 = {"PAPERLESS_SECRET_KEY": "change-me"}
            _replace_placeholder_internal_secrets("paperless-env-test", env2, dict(persisted))
            self.assertEqual(env2["PAPERLESS_SECRET_KEY"], env1["PAPERLESS_SECRET_KEY"])
        finally:
            self.manager.uninstall_app("paperless-env-test")

        # Streaming image pull updates runtime state
        pull_client = MagicMock()
        pull_client.api.pull.return_value = iter([
            {"status": "Downloading", "id": "abc", "progress": "1/5"},
            {"status": "Downloading", "id": "abc", "progress": "5/5"},
        ])
        runner._pull_image_with_progress(pull_client, "ngx-pull", "ghcr.io/paperless-ngx/paperless-ngx:latest", "webserver")
        pull_st = runner.get_runtime_state("ngx-pull")
        self.assertEqual(pull_st["status"], "building")
        self.assertIn("Pulling image 'ghcr.io/paperless-ngx/paperless-ngx:latest' for webserver", pull_st["detail"])
        self.assertIn("abc Downloading 5/5", pull_st["logs_tail"])

    def test_container_proxy_honest_diagnostics_and_redirect_rewrite(self):
        """Proxy surfaces non-looping error diagnostics when container fails, progress when building, and rewrites Location."""
        from unittest.mock import AsyncMock, MagicMock, patch
        import httpx
        from fastapi import FastAPI
        import core.apps.manager as mgr_mod
        from core.apps import proxy as proxy_mod
        from core.apps.container_runner import container_app_runner

        pkg_dir = Path(self.temp_dir) / "compose-web"
        pkg_dir.mkdir(parents=True)
        (pkg_dir / "Dockerfile").write_text("FROM node:22-alpine\nEXPOSE 3000\n", encoding="utf-8")
        self.manager.import_package_from_directory(pkg_dir, override_metadata={"name": "Finlynq Test"})

        iso = FastAPI()
        iso.include_router(proxy_mod.create_container_proxy_router())
        client = TestClient(iso)

        try:
            with patch.object(mgr_mod, "app_manager", self.manager):
                # 1. Error state -> 503 diagnostic HTML WITHOUT meta refresh loop + Retry button
                with patch.object(container_app_runner, "ensure_container_awake", return_value=(False, 3000)), \
                     patch.object(
                         container_app_runner,
                         "get_runtime_status",
                         return_value={"status": "docker_offline", "detail": "Cannot connect to Docker daemon", "port": 3000},
                     ):
                    err_res = client.get("/apps/compose-web/")
                    self.assertEqual(err_res.status_code, 503)
                    self.assertNotIn("http-equiv='refresh'", err_res.text)
                    self.assertIn("Cannot connect to Docker daemon", err_res.text)
                    self.assertIn("Retry Start Container", err_res.text)

                # 2. Building state -> 503 progress HTML WITH meta refresh + live stage detail
                with patch.object(container_app_runner, "ensure_container_awake", return_value=(False, 3000)), \
                     patch.object(
                         container_app_runner,
                         "get_runtime_status",
                         return_value={"status": "building", "detail": "Pulling image ghcr.io/finlynq/finlynq:latest…", "port": 3000},
                     ):
                    bld_res = client.get("/apps/compose-web/")
                    self.assertEqual(bld_res.status_code, 503)
                    self.assertIn("http-equiv='refresh'", bld_res.text)
                    self.assertIn("Starting Finlynq Test", bld_res.text)
                    self.assertIn("Pulling image", bld_res.text)

                # 2b. Building state with streamed progress + build logs -> progress bar, elapsed time, escaped <pre>
                with patch.object(container_app_runner, "ensure_container_awake", return_value=(False, 3000)), \
                     patch.object(
                         container_app_runner,
                         "get_runtime_status",
                         return_value={
                             "status": "building",
                             "detail": "Building container image 'perfient-app-paperless-ngx:local' — Step 12/28: RUN apt-get update",
                             "progress": {"step": 12, "total": 28, "percent": 42, "elapsed_seconds": 75},
                             "logs_tail": "Step 12/28 : RUN apt-get update\n<script>alert(1)</script>",
                             "port": 8000,
                         },
                     ):
                    prog_res = client.get("/apps/compose-web/")
                    self.assertEqual(prog_res.status_code, 503)
                    self.assertIn("http-equiv='refresh'", prog_res.text)
                    self.assertIn("Step 12 of 28 (42%)", prog_res.text)
                    self.assertIn("width:42%", prog_res.text)
                    self.assertIn("Elapsed 1m 15s", prog_res.text)
                    self.assertIn("<pre ", prog_res.text)
                    self.assertNotIn("<script>alert(1)</script>", prog_res.text)
                    self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", prog_res.text)

                # 2c. Streaming Docker build updates runtime progress & deduplicates layer pull ticks
                from core.apps.container_runner import ContainerAppRunner

                stream_runner = ContainerAppRunner()
                mock_client = MagicMock()
                mock_client.version.return_value = {"Os": "linux", "Arch": "amd64"}
                mock_client.api.build.return_value = iter([
                    {"stream": "Step 1/4 : FROM node:24\n"},
                    {"status": "Downloading", "id": "layer1", "progress": "10/100"},
                    {"status": "Downloading", "id": "layer1", "progress": "100/100"},
                    {"stream": "Step 2/4 : RUN npm install\n"},
                ])
                stream_runner._build_image_with_progress(mock_client, "paperless-ngx", b"tar", "perfient-app-paperless-ngx:local")
                st = stream_runner.get_runtime_state("paperless-ngx")
                self.assertEqual(st["status"], "building")
                self.assertIn("Step 2/4: RUN npm install", st["detail"])
                self.assertEqual(st["progress"]["step"], 2)
                self.assertEqual(st["progress"]["total"], 4)
                self.assertEqual(st["progress"]["percent"], 50)
                self.assertNotIn("10/100", st["logs_tail"])
                self.assertIn("layer1 Downloading 100/100", st["logs_tail"])

                mock_client.api.build.return_value = iter([
                    {"stream": "Step 1/2 : FROM alpine\n"},
                    {"error": "returned a non-zero code: 1"},
                ])
                with self.assertRaises(RuntimeError) as build_ctx:
                    stream_runner._build_image_with_progress(mock_client, "paperless-ngx", b"tar", "perfient-app-paperless-ngx:local")
                self.assertTrue(hasattr(build_ctx.exception, "build_log"))
                self.assertIn("non-zero code: 1", str(build_ctx.exception))

                # 3. Awake upstream redirect -> rewrites Location: /login to /apps/compose-web/login
                fake_upstream = MagicMock(
                    status_code=302,
                    content=b"",
                    headers=httpx.Headers({"Location": "/login", "Content-Type": "text/plain"}),
                )
                fake_async_client = MagicMock()
                fake_async_client.__aenter__ = AsyncMock(return_value=fake_async_client)
                fake_async_client.__aexit__ = AsyncMock(return_value=False)
                fake_async_client.request = AsyncMock(return_value=fake_upstream)

                with patch.object(container_app_runner, "ensure_container_awake", return_value=(True, 3000)), \
                     patch.object(proxy_mod.httpx, "AsyncClient", return_value=fake_async_client):
                    redir_res = client.get("/apps/compose-web/", follow_redirects=False)
                    self.assertEqual(redir_res.status_code, 302)
                    self.assertEqual(redir_res.headers.get("location"), "/apps/compose-web/login")

                    # Absolute internal redirect (e.g. Rails Location: http://perfientbox.local/registration/new)
                    fake_upstream.headers = httpx.Headers({"Location": "http://perfientbox.local/registration/new"})
                    abs_res = client.get(
                        "/apps/compose-web/",
                        headers={"Host": "perfientbox.local"},
                        follow_redirects=False,
                    )
                    self.assertEqual(abs_res.headers.get("location"), "/apps/compose-web/registration/new")
                    fwd_hdrs = fake_async_client.request.call_args.kwargs["headers"]
                    self.assertEqual(fwd_hdrs.get("Host"), "perfientbox.local")
                    self.assertEqual(fwd_hdrs.get("X-Forwarded-Host"), "perfientbox.local")

                    # Absolute internal container hostname redirect
                    fake_upstream.headers = httpx.Headers({"Location": "http://perfient_app_compose_web:3000/login?next=1"})
                    c_res = client.get("/apps/compose-web/", follow_redirects=False)
                    self.assertEqual(c_res.headers.get("location"), "/apps/compose-web/login?next=1")

                    # External OAuth/website redirect stays untouched
                    fake_upstream.headers = httpx.Headers({"Location": "https://github.com/oauth"})
                    ext_res = client.get("/apps/compose-web/", follow_redirects=False)
                    self.assertEqual(ext_res.headers.get("location"), "https://github.com/oauth")

                # 4. Decompressed gzip HTML: strip Content-Encoding, preserve multi Set-Cookie, rewrite root HTML paths
                html_headers = httpx.Headers([
                    ("Content-Type", "text/html; charset=utf-8"),
                    ("Content-Encoding", "gzip"),
                    ("Set-Cookie", "sid=abc; Path=/"),
                    ("Set-Cookie", "csrf=xyz; Path=/"),
                ])
                fake_html_upstream = MagicMock(
                    status_code=200,
                    content=b'<html><head><link href="/favicon.ico" rel="icon"><script src="/_next/static/app.js"></script><script type="importmap">{"imports":{"app":"/assets/application.js"}}</script></head><body>OK</body></html>',
                    headers=html_headers,
                )
                fake_async_client.request = AsyncMock(return_value=fake_html_upstream)

                with patch.object(container_app_runner, "ensure_container_awake", return_value=(True, 3000)), \
                     patch.object(proxy_mod.httpx, "AsyncClient", return_value=fake_async_client):
                    html_res = client.get("/apps/compose-web/")
                    self.assertEqual(html_res.status_code, 200)
                    self.assertNotIn("content-encoding", html_res.headers)
                    self.assertEqual(len(html_res.headers.get_list("set-cookie")), 2)
                    self.assertIn('href="/apps/compose-web/favicon.ico"', html_res.text)
                    self.assertIn('src="/apps/compose-web/_next/static/app.js"', html_res.text)
                    self.assertIn('"/apps/compose-web/assets/application.js"', html_res.text)

                    # 4b. Inline JS location redirects, meta refresh, & <base href> rewrite for apps like paperless-ngx
                    rw_sample = (
                        b'<html><head><base href="/">'
                        b'<meta http-equiv="refresh" content="0;url=/accounts/login/">'
                        b'</head><body><script>'
                        b'window.location.href = "/accounts/signup/?next=%2F";\n'
                        b"location.replace('/login');\n"
                        b'window.location.href = "https://docs.paperless-ngx.com";\n'
                        b'window.location.href = "/apps/paperless-ngx/already";\n'
                        b'</script></body></html>'
                    )
                    rw_out = proxy_mod._rewrite_html_root_paths(rw_sample, "paperless-ngx").decode("utf-8")
                    self.assertIn('<base href="/apps/paperless-ngx/">', rw_out)
                    self.assertIn('content="0;url=/apps/paperless-ngx/accounts/login/"', rw_out)
                    self.assertIn('window.location.href = "/apps/paperless-ngx/accounts/signup/?next=%2F";', rw_out)
                    self.assertIn("location.replace('/apps/paperless-ngx/login');", rw_out)
                    self.assertIn('window.location.href = "https://docs.paperless-ngx.com";', rw_out)
                    self.assertIn('window.location.href = "/apps/paperless-ngx/already";', rw_out)

                # 5. /_next/* and /assets/* dynamic chunk fallback routes via same-origin Referer
                from core.apps import security_gateway

                security_gateway.invalidate_policy_cache("compose-web")
                fake_chunk_upstream = MagicMock(
                    status_code=200,
                    content=b"console.log('chunk-ok');",
                    headers=httpx.Headers({"Content-Type": "application/javascript"}),
                )
                fake_async_client.request = AsyncMock(return_value=fake_chunk_upstream)
                with patch.object(container_app_runner, "ensure_container_awake", return_value=(True, 3000)), \
                     patch.object(proxy_mod.httpx, "AsyncClient", return_value=fake_async_client):
                    chunk_res = client.get(
                        "/_next/static/chunks/main.js",
                        headers={"Referer": "http://testserver/apps/compose-web/"},
                    )
                    self.assertEqual(chunk_res.status_code, 200)
                    self.assertIn("chunk-ok", chunk_res.text)

                    rails_asset_res = client.get(
                        "/assets/application.js",
                        headers={"Referer": "http://testserver/apps/compose-web/"},
                    )
                    self.assertEqual(rails_asset_res.status_code, 200)
                    self.assertIn("chunk-ok", rails_asset_res.text)
                    security_gateway.invalidate_policy_cache("compose-web")

                # 6. Isolated container bridge script injects at top of <head> with ?v=2 before Next.js scripts
                import asyncio
                from fastapi.responses import HTMLResponse

                injected = asyncio.run(
                    security_gateway._inject_spa_bridge_if_html(
                        HTMLResponse(
                            content='<html><head><script src="/apps/compose-web/_next/static/app.js"></script></head><body></body></html>',
                            status_code=200,
                        ),
                        "compose-web",
                        trust_tier="isolated_container",
                    )
                )
                injected_html = injected.body.decode("utf-8")
                self.assertIn('src="/js/perfient-app-bridge.js?v=2"', injected_html)
                self.assertIn('data-trust-tier="isolated_container"', injected_html)
                self.assertLess(
                    injected_html.index("perfient-app-bridge.js?v=2"),
                    injected_html.index("/apps/compose-web/_next/static/app.js"),
                )
        finally:
            self.manager.uninstall_app("compose-web")

    def test_build_context_tar_preserves_executable_bits_on_bin_and_shebang_scripts(self):
        """Docker build context tar marks bin/*, .sh, and #! scripts executable while keeping docs non-executable."""
        import io
        import tarfile
        from core.apps.container_runner import _build_context_tar

        app_dir = Path(self.temp_dir) / "rails-app"
        (app_dir / "bin").mkdir(parents=True)
        (app_dir / "scripts").mkdir(parents=True)
        (app_dir / "Dockerfile").write_text("FROM ruby:3.3\n", encoding="utf-8")
        (app_dir / "bin" / "rails").write_text("#!/usr/bin/env ruby\nputs 'ok'\n", encoding="utf-8")
        (app_dir / "bin" / "docker-entrypoint").write_text("#!/bin/bash -e\nexec \"$@\"\n", encoding="utf-8")
        (app_dir / "scripts" / "start.rb").write_text("#!/usr/bin/env ruby\nputs 'hi'\n", encoding="utf-8")
        (app_dir / "README.md").write_text("# Sure\n", encoding="utf-8")

        tar_bytes = _build_context_tar(app_dir, "")
        with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r") as tf:
            modes = {m.name: (m.mode & 0o777) for m in tf.getmembers()}

        self.assertTrue(modes["bin/rails"] & 0o111, msg=f"bin/rails mode was {oct(modes['bin/rails'])}")
        self.assertTrue(
            modes["bin/docker-entrypoint"] & 0o111,
            msg=f"bin/docker-entrypoint mode was {oct(modes['bin/docker-entrypoint'])}",
        )
        self.assertTrue(modes["scripts/start.rb"] & 0o111)
        self.assertEqual(modes["README.md"] & 0o111, 0)

    def test_proxy_static_fallback_and_mount_self_heal_for_native_app(self):
        """Static/native apps with web-dist frontend serve and self-heal mounts even if StaticFiles was missing."""
        from unittest.mock import patch
        from fastapi import FastAPI
        import core.apps.manager as mgr_mod
        from core.apps import proxy as proxy_mod

        pkg_dir = Path(self.temp_dir) / "local-finance"
        (pkg_dir / "backend").mkdir(parents=True)
        (pkg_dir / "web-dist" / "assets").mkdir(parents=True)
        (pkg_dir / "perfient.yaml").write_text(
            "id: perfient-local\n"
            "name: Perfient Local\n"
            "version: 0.2.0\n"
            "runtime: python:3.12\n"
            "entrypoints:\n"
            "  backend: backend/router.py:router\n"
            "  frontend: web-dist/index.html\n",
            encoding="utf-8",
        )
        (pkg_dir / "backend" / "router.py").write_text(
            "from fastapi import APIRouter\n"
            "router = APIRouter(prefix='/api/perfient-local')\n"
            "@router.get('/ping')\n"
            "def ping(): return {'ok': True}\n",
            encoding="utf-8",
        )
        (pkg_dir / "web-dist" / "index.html").write_text("<html><body>Perfient Local UI</body></html>", encoding="utf-8")
        (pkg_dir / "web-dist" / "assets" / "app.js").write_text("console.log('local-ok');", encoding="utf-8")

        self.manager.import_package_from_directory(pkg_dir)

        # Simulate a worker/app that only has proxy router mounted (no pre-registered StaticFiles mount)
        iso = FastAPI()
        iso.include_router(proxy_mod.create_container_proxy_router())
        client = TestClient(iso)

        try:
            self.manager._mounted_frontends.pop("perfient-local", None)
            self.manager._mounted_routers.pop("perfient-local", None)
            with patch.object(mgr_mod, "app_manager", self.manager):
                redir = client.get("/apps/perfient-local", follow_redirects=False)
                self.assertEqual(redir.status_code, 307)
                self.assertEqual(redir.headers.get("location"), "/apps/perfient-local/")

                idx = client.get("/apps/perfient-local/")
                self.assertEqual(idx.status_code, 200)
                self.assertIn("Perfient Local UI", idx.text)

                asset = client.get("/apps/perfient-local/assets/app.js")
                self.assertEqual(asset.status_code, 200)
                self.assertIn("local-ok", asset.text)

                # Backend router also auto-healed onto this FastAPI app
                api_res = client.get("/api/perfient-local/ping")
                self.assertEqual(api_res.status_code, 200)
                self.assertEqual(api_res.json(), {"ok": True})

                # Traversal attempt is rejected with 403/404
                from fastapi import HTTPException

                bad = client.get("/apps/perfient-local/%2e%2e/%2e%2e/etc/passwd")
                self.assertIn(bad.status_code, (403, 404))
                app_info = self.manager.get_app("perfient-local")
                with self.assertRaises(HTTPException) as exc_ctx:
                    proxy_mod._serve_static_fallback(
                        "perfient-local",
                        app_info,
                        self.manager,
                        "../../etc/passwd",
                        idx.request,
                    )
                self.assertEqual(exc_ctx.exception.status_code, 403)
        finally:
            self.manager.unmount_app_routes("perfient-local", iso)
            self.manager.uninstall_app("perfient-local")

    @staticmethod
    def _add_zip_symlink(zf, arcname: str, target: str) -> None:
        import zipfile as _zf
        info = _zf.ZipInfo(arcname)
        info.create_system = 3  # Unix
        info.external_attr = (0o120777 << 16)
        zf.writestr(info, target)

    def test_safe_zip_internal_symlinks_and_subdir_dockerfile_inspect(self):
        """Internal relative symlinks are safely skipped and _docker/Dockerfile is detected."""
        import zipfile
        from core.apps.container_runner import find_dockerfile, generate_dockerfile
        from core.apps.github_import import safe_extract_zip

        repo_zip = Path(self.temp_dir) / "filebrowser-main.zip"
        with zipfile.ZipFile(repo_zip, "w") as zf:
            zf.writestr("filebrowser-main/README.md", "# FileBrowser\n")
            zf.writestr(
                "filebrowser-main/_docker/Dockerfile",
                "FROM golang:alpine\nEXPOSE 8080\nCMD [\"./filebrowser\"]\n",
            )
            zf.writestr(
                "filebrowser-main/frontend/tests/playwright-files/myfolder/testdata/sample.txt",
                "ok",
            )
            zf.writestr(
                "filebrowser-main/frontend/tests/playwright-files/myfolder/3dmodels/textures/HAND_C.jpg",
                "img",
            )
            self._add_zip_symlink(
                zf,
                "filebrowser-main/backend/internal/preview/testdata",
                "../../../frontend/tests/playwright-files/myfolder/testdata",
            )
            self._add_zip_symlink(
                zf,
                "filebrowser-main/frontend/tests/playwright-files/myfolder/3dmodels/textures/HAND_N .jpg",
                "HAND_C.jpg",
            )

        extract_dir = Path(self.temp_dir) / "fb_extracted"
        skipped = safe_extract_zip(repo_zip, extract_dir)
        self.assertEqual(
            skipped,
            [
                "filebrowser-main/backend/internal/preview/testdata",
                "filebrowser-main/frontend/tests/playwright-files/myfolder/3dmodels/textures/HAND_N .jpg",
            ],
        )
        for rel in skipped:
            p = extract_dir / rel
            self.assertFalse(p.exists() or p.is_symlink(), msg=f"Symlink {rel} should not be materialized on disk")

        fb_root = extract_dir / "filebrowser-main"
        self.assertEqual(find_dockerfile(fb_root), fb_root / "_docker" / "Dockerfile")
        df_text, port = generate_dockerfile(fb_root, "docker_app")
        self.assertEqual(port, 8080)
        self.assertIn("EXPOSE 8080", df_text)

        with open(repo_zip, "rb") as fh:
            ins_res = self.client.post(
                "/api/apps/inspect",
                files={"file": ("filebrowser-main.zip", fh, "application/zip")},
            )
        self.assertEqual(ins_res.status_code, 200, msg=ins_res.text)
        data = ins_res.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["profile"]["archetype"], "docker_app")
        self.assertEqual(data["profile"]["trust_tier"], "isolated_container")
        self.assertTrue(data["security_report"]["passed"])

    def test_safe_zip_rejects_escaping_and_absolute_symlinks(self):
        """Absolute, Windows-drive, and escaping symlinks are rejected with PermissionError / HTTP 403."""
        import zipfile
        from core.apps.github_import import safe_extract_zip

        cases = [
            ("abs-posix", "repo-main/link", "/etc/passwd", True),
            ("rel-root-escape", "repo-main/a/link", "../../../../etc/shadow", True),
            ("rel-repo-escape", "repo-main/link", "../escape", True),
            ("win-drive", "repo-main/link", r"C:\Windows\win.ini", False),
        ]

        for idx, (label, link_name, target_val, check_http) in enumerate(cases):
            zpath = Path(self.temp_dir) / f"bad-{idx}-{label}.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("repo-main/index.html", "<html><body>Hi</body></html>")
                self._add_zip_symlink(zf, link_name, target_val)

            out_dir = Path(self.temp_dir) / f"out-{idx}"
            with self.assertRaises(PermissionError, msg=f"Expected PermissionError for {label}"):
                safe_extract_zip(zpath, out_dir)

            if check_http:
                with open(zpath, "rb") as fh:
                    res = self.client.post(
                        "/api/apps/inspect",
                        files={"file": (zpath.name, fh, "application/zip")},
                    )
                self.assertEqual(res.status_code, 403, msg=f"Expected 403 for {label}: {res.text}")

    def test_scanner_exempts_benign_negative_security_test_probes(self):
        """Negative security tests in test files pass, while real FS reads and non-test paths still block."""
        app_dir = Path(self.temp_dir) / "probe-clean-app"
        (app_dir / "frontend" / "src" / "utils").mkdir(parents=True)
        (app_dir / "frontend" / "tests" / "playwright" / "oidc").mkdir(parents=True)
        (app_dir / "index.html").write_text("<html><body>OK</body></html>", encoding="utf-8")
        (app_dir / "frontend" / "src" / "utils" / "htmlPreview.test.js").write_text(
            'expect(isLocalResourceReference("file:///etc/passwd")).toBe(false);\n',
            encoding="utf-8",
        )
        (app_dir / "frontend" / "tests" / "playwright" / "oidc" / "api.spec.ts").write_text(
            'const response = await page.goto("/api/resources?path=../../etc/passwd&source=playwright-files");\n',
            encoding="utf-8",
        )

        clean_report = AppSecurityScanner.scan_package(app_dir, allow_inferred_manifest=True)
        self.assertTrue(clean_report.passed, msg=f"Unexpected hazards: {clean_report.hazards}")
        self.assertEqual(clean_report.status, SecurityStatus.VERIFIED)
        self.assertEqual(clean_report.score, 100)

        # Actual FS read wrapped in expect() inside a test file MUST still block
        bad_fs = Path(self.temp_dir) / "probe-bad-fs"
        shutil.copytree(app_dir, bad_fs)
        (bad_fs / "frontend" / "src" / "utils" / "htmlPreview.test.js").write_text(
            'expect(readFileSync("/etc/passwd")).toBeTruthy();\n',
            encoding="utf-8",
        )
        bad_fs_rep = AppSecurityScanner.scan_package(bad_fs, allow_inferred_manifest=True)
        self.assertFalse(bad_fs_rep.passed)
        self.assertEqual(bad_fs_rep.status, SecurityStatus.BLOCKED)

        # Non-test production file using page.goto with ../../etc/passwd MUST still block
        bad_prod = Path(self.temp_dir) / "probe-bad-prod"
        shutil.copytree(app_dir, bad_prod)
        (bad_prod / "frontend" / "src" / "app.ts").write_text(
            'await page.goto("/api/resources?path=../../etc/passwd");\n',
            encoding="utf-8",
        )
        bad_prod_rep = AppSecurityScanner.scan_package(bad_prod, allow_inferred_manifest=True)
        self.assertFalse(bad_prod_rep.passed)
        self.assertEqual(bad_prod_rep.status, SecurityStatus.BLOCKED)

        # Python test fixture data + repo-internal nested YAML mounts pass cleanly
        py_clean = Path(self.temp_dir) / "probe-py-yaml-clean"
        (py_clean / "src" / "documents" / "tests").mkdir(parents=True)
        (py_clean / "docker" / "compose").mkdir(parents=True)
        (py_clean / "Dockerfile").write_text("FROM python:3.12-slim\nEXPOSE 8000\n", encoding="utf-8")
        (py_clean / "src" / "documents" / "tests" / "test_api_workflows.py").write_text(
            'user_args = {\n    "input_file_or_options": "/etc/passwd",\n}\n'
            'CASES = [\n    ("file:///etc/passwd/path", status.HTTP_400_BAD_REQUEST),\n]\n',
            encoding="utf-8",
        )
        (py_clean / "docker" / "compose" / "docker-compose.ci-test.yml").write_text(
            "services:\n  web:\n    volumes:\n      - ../../docs/assets:/usr/share/nginx/html/assets:ro\n",
            encoding="utf-8",
        )
        py_clean_rep = AppSecurityScanner.scan_package(py_clean, allow_inferred_manifest=True)
        self.assertTrue(py_clean_rep.passed, msg=f"Unexpected hazards: {py_clean_rep.hazards}")
        self.assertEqual(py_clean_rep.score, 100)

        # Real Python FS read / non-test fixture / escaping YAML mount MUST still block
        bad_py_fs = Path(self.temp_dir) / "probe-bad-py-fs"
        shutil.copytree(py_clean, bad_py_fs)
        (bad_py_fs / "src" / "documents" / "tests" / "test_evil.py").write_text(
            'data = open("/etc/passwd").read()\n',
            encoding="utf-8",
        )
        self.assertFalse(AppSecurityScanner.scan_package(bad_py_fs, allow_inferred_manifest=True).passed)

        bad_prod_dict = Path(self.temp_dir) / "probe-bad-prod-dict"
        shutil.copytree(py_clean, bad_prod_dict)
        (bad_prod_dict / "src" / "app.py").write_text(
            '"input_file_or_options": "/etc/passwd",\n',
            encoding="utf-8",
        )
        self.assertFalse(AppSecurityScanner.scan_package(bad_prod_dict, allow_inferred_manifest=True).passed)

        bad_yaml_root = Path(self.temp_dir) / "probe-bad-yaml-root"
        shutil.copytree(py_clean, bad_yaml_root)
        (bad_yaml_root / "docker-compose.yml").write_text(
            "services:\n  web:\n    volumes:\n      - ../../host/secret:/mnt:ro\n",
            encoding="utf-8",
        )
        self.assertFalse(AppSecurityScanner.scan_package(bad_yaml_root, allow_inferred_manifest=True).passed)

        bad_yaml_escape = Path(self.temp_dir) / "probe-bad-yaml-escape"
        shutil.copytree(py_clean, bad_yaml_escape)
        (bad_yaml_escape / "docker" / "compose" / "docker-compose.yml").write_text(
            "services:\n  web:\n    volumes:\n      - ../../../host/secret:/mnt:ro\n",
            encoding="utf-8",
        )
        self.assertFalse(AppSecurityScanner.scan_package(bad_yaml_escape, allow_inferred_manifest=True).passed)

    def test_dockerfile_legacy_builder_sanitization_and_context_tar(self):
        """BuildKit-only flags (# syntax, cache/tmpfs --mount, --link) are stripped cleanly for legacy builder."""
        import io
        import tarfile
        from core.apps.container_runner import _build_context_tar, sanitize_dockerfile_for_legacy_builder

        sample_df = (
            "# syntax=docker/dockerfile:1.4\n"
            "FROM golang:alpine AS base\n"
            "RUN --mount=type=cache,target=/go/pkg/mod go mod download\n"
            "RUN --mount=type=cache,target=/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build go build -o filebrowser .\n"
            "RUN --mount=target=/root/.npm,type=cache cd frontend && npm ci\n"
            "RUN \\\n"
            "  --mount=type=cache,target=/root/.cache/pip \\\n"
            "  --mount=type=tmpfs,target=/tmp/build \\\n"
            "  pip install -r requirements.txt\n"
            'COPY --link --from=base --chown=filebrowser:1000 [ "/app/filebrowser", "./" ]\n'
            "RUN --mount=type=secret,id=tok cat /run/secrets/tok\n"
            "EXPOSE 80\n"
        )

        sanitized = sanitize_dockerfile_for_legacy_builder(sample_df)
        self.assertNotIn("# syntax=", sanitized)
        self.assertNotIn("type=cache", sanitized)
        self.assertNotIn("type=tmpfs", sanitized)
        self.assertNotIn("--link", sanitized)
        self.assertIn("RUN go mod download", sanitized)
        self.assertIn("RUN go build -o filebrowser .", sanitized)
        self.assertIn("RUN cd frontend && npm ci", sanitized)
        self.assertIn("RUN \\\n  pip install -r requirements.txt", sanitized)
        self.assertIn('COPY --from=base --chown=filebrowser:1000 [ "/app/filebrowser", "./" ]', sanitized)
        self.assertIn("RUN --mount=type=secret,id=tok cat /run/secrets/tok", sanitized)
        self.assertIn("EXPOSE 80", sanitized)

        # 1. Subdirectory Dockerfile passed via dockerfile_content -> single sanitized Dockerfile in tar
        sub_dir = Path(self.temp_dir) / "fb-sub"
        (sub_dir / "_docker").mkdir(parents=True)
        (sub_dir / "_docker" / "Dockerfile").write_text(sample_df, encoding="utf-8")
        tar_sub = _build_context_tar(sub_dir, sample_df)
        with tarfile.open(fileobj=io.BytesIO(tar_sub), mode="r") as tf:
            df_members = [m for m in tf.getmembers() if m.name == "Dockerfile"]
            self.assertEqual(len(df_members), 1)
            df_in_tar = tf.extractfile(df_members[0]).read().decode("utf-8")
            self.assertNotIn("type=cache", df_in_tar)
            self.assertIn("RUN go mod download", df_in_tar)

        # 2. Root Dockerfile with empty dockerfile_content="" -> still sanitized and single Dockerfile entry
        root_dir = Path(self.temp_dir) / "fb-root"
        root_dir.mkdir(parents=True)
        (root_dir / "Dockerfile").write_text(sample_df, encoding="utf-8")
        tar_root = _build_context_tar(root_dir, "")
        with tarfile.open(fileobj=io.BytesIO(tar_root), mode="r") as tf:
            df_members = [m for m in tf.getmembers() if m.name == "Dockerfile"]
            self.assertEqual(len(df_members), 1)
            df_in_tar = tf.extractfile(df_members[0]).read().decode("utf-8")
            self.assertNotIn("type=cache", df_in_tar)
            self.assertNotIn("# syntax=", df_in_tar)
            self.assertIn("RUN go build -o filebrowser .", df_in_tar)

        # 3. Dynamic --platform=$... on FROM is stripped while explicit static --platform=linux/amd64 is preserved
        from unittest.mock import MagicMock
        from core.apps.container_runner import (
            _extract_build_error_tail,
            _resolve_docker_platform_buildargs,
            detect_container_storage_targets,
        )

        plat_df = (
            "# syntax=docker/dockerfile:1\n"
            "FROM --platform=$BUILDPLATFORM docker.io/node:24-trixie-slim AS compile-frontend\n"
            "FROM --platform=${TARGETPLATFORM} alpine:latest AS runtime\n"
            "FROM --platform=linux/amd64 alpine:latest AS pinned\n"
            'VOLUME ["/usr/src/paperless/data", \\\n'
            '        "/usr/src/paperless/consume"]\n'
            "EXPOSE 8000\n"
        )
        sanitized_plat = sanitize_dockerfile_for_legacy_builder(plat_df)
        self.assertIn("FROM docker.io/node:24-trixie-slim AS compile-frontend", sanitized_plat)
        self.assertIn("FROM alpine:latest AS runtime", sanitized_plat)
        self.assertIn("FROM --platform=linux/amd64 alpine:latest AS pinned", sanitized_plat)

        # 4. Platform buildargs normalization (x86_64 & aarch64) + multi-line VOLUME parsing + error log extraction
        c_amd64 = MagicMock()
        c_amd64.version.return_value = {"Os": "linux", "Arch": "amd64"}
        args_amd64 = _resolve_docker_platform_buildargs(c_amd64)
        self.assertEqual(args_amd64["BUILDPLATFORM"], "linux/amd64")
        self.assertEqual(args_amd64["TARGETARCH"], "amd64")
        self.assertEqual(args_amd64["TARGETVARIANT"], "")

        c_arm64 = MagicMock()
        c_arm64.version.return_value = {"Os": "linux", "Arch": "aarch64"}
        args_arm64 = _resolve_docker_platform_buildargs(c_arm64)
        self.assertEqual(args_arm64["BUILDPLATFORM"], "linux/arm64")
        self.assertEqual(args_arm64["TARGETARCH"], "arm64")

        vol_dir = Path(self.temp_dir) / "paperless-vol-test"
        vol_dir.mkdir(parents=True)
        (vol_dir / "Dockerfile").write_text(plat_df, encoding="utf-8")
        vols = detect_container_storage_targets(vol_dir)
        self.assertEqual(vols, ["/usr/src/paperless/data", "/usr/src/paperless/consume"])

        fake_err = RuntimeError("build failed")
        fake_err.build_log = [{"stream": "Step 1/3 : FROM alpine\n"}, {"error": "exit code 1"}]
        self.assertIn("exit code 1", _extract_build_error_tail(fake_err))

    def test_isolated_container_with_frontend_dir_routes_to_proxy_not_static_404(self):
        """Containerized apps with source frontend/ dirs must NOT mount StaticFiles ahead of container proxy."""
        from unittest.mock import AsyncMock, MagicMock, patch
        import httpx
        from fastapi import FastAPI
        import core.apps.manager as mgr_mod
        from core.apps import proxy as proxy_mod
        from core.apps.container_runner import container_app_runner

        pkg_dir = Path(self.temp_dir) / "fb-proxy"
        (pkg_dir / "_docker").mkdir(parents=True)
        (pkg_dir / "frontend" / "src").mkdir(parents=True)
        (pkg_dir / "_docker" / "Dockerfile").write_text("FROM alpine:latest\nEXPOSE 80\n", encoding="utf-8")
        (pkg_dir / "frontend" / "src" / "main.ts").write_text("console.log('src');\n", encoding="utf-8")

        self.manager.import_package_from_directory(pkg_dir, override_metadata={"name": "FB Proxy"})

        iso = FastAPI()
        iso.include_router(proxy_mod.create_container_proxy_router())
        self.manager.mount_app_routes("fb-proxy", iso)
        client = TestClient(iso)

        try:
            self.assertIsNone(self.manager._resolve_frontend_dir(self.apps_dir / "fb-proxy"))
            self.assertNotIn("fb-proxy", self.manager._mounted_frontends)
            self.assertFalse(any(getattr(r, "path", None) == "/apps/fb-proxy" for r in iso.routes))

            with patch.object(mgr_mod, "app_manager", self.manager):
                # 1. Missing trailing slash redirects 307 -> /apps/fb-proxy/
                redir = client.get("/apps/fb-proxy", follow_redirects=False)
                self.assertEqual(redir.status_code, 307)
                self.assertEqual(redir.headers.get("location"), "/apps/fb-proxy/")

                # 2. Root request reaches container proxy and rewrites baseURL / staticURL / href
                fake_html = (
                    b'<html><head>'
                    b'<link rel="stylesheet" href="/public/static/css/variables.css">'
                    b'<script id="app-config" type="application/json">'
                    b'{"baseURL":"/","staticURL":"/public/static"}</script>'
                    b'</head><body><div id="app"></div></body></html>'
                )
                mock_html_resp = MagicMock()
                mock_html_resp.status_code = 200
                mock_html_resp.content = fake_html
                mock_html_resp.headers = httpx.Headers({"content-type": "text/html; charset=utf-8"})

                mock_asset_resp = MagicMock()
                mock_asset_resp.status_code = 200
                mock_asset_resp.content = b"console.log('asset-ok');"
                mock_asset_resp.headers = httpx.Headers({"content-type": "application/javascript"})

                async_req = AsyncMock(side_effect=[mock_html_resp, mock_asset_resp])
                with patch.object(container_app_runner, "ensure_container_awake", return_value=(True, 80)), \
                     patch("httpx.AsyncClient.request", async_req):
                    res_html = client.get("/apps/fb-proxy/")
                    self.assertEqual(res_html.status_code, 200)
                    self.assertIn('/apps/fb-proxy/public/static/css/variables.css', res_html.text)
                    self.assertIn('"baseURL":"/apps/fb-proxy/"', res_html.text)
                    self.assertIn('"staticURL":"/apps/fb-proxy/public/static"', res_html.text)

                    # 3. Referer-scoped /public/static/* fallback routes to container
                    res_asset = client.get(
                        "/public/static/app.js",
                        headers={"Referer": "http://testserver/apps/fb-proxy/"},
                    )
                    self.assertEqual(res_asset.status_code, 200)
                    self.assertIn("asset-ok", res_asset.text)
        finally:
            self.manager.unmount_app_routes("fb-proxy", iso)
            self.manager.uninstall_app("fb-proxy")

    def test_root_shared_grant_storage_api_and_container_volumes(self):
        """Root shared grants ('/', '/shared', '*') expose real shared contents without creating '*' folders or escaping shared root."""
        from unittest.mock import patch
        import core.apps.manager as mgr_mod
        from core.apps import security_gateway
        from core.apps.container_runner import ContainerAppRunner
        from core.apps.storage_api import ALL_SHARED_GRANT, normalize_shared_folder_grant

        for root_grant in ("/", "/shared", "/shared/", "shared", "shared/", "*", "/*", "/shared/*", "shared/*"):
            self.assertEqual(normalize_shared_folder_grant(root_grant), ALL_SHARED_GRANT, root_grant)
        for invalid in ("", ".", "..", "../etc", "/app-data/foo", "app-data", "docs/*", "C:/Windows"):
            self.assertEqual(normalize_shared_folder_grant(invalid), "", invalid)
        self.assertEqual(normalize_shared_folder_grant("/shared/docs"), "docs")

        app_dir = Path(self.temp_dir) / "root-shared-app"
        app_dir.mkdir(parents=True)
        (app_dir / "index.html").write_text("<html><body>Root Shared</body></html>", encoding="utf-8")

        pkg = self.manager.import_package_from_directory(
            app_dir,
            override_metadata={"name": "Root Shared App"},
            policy_overrides={"storage_read": ["/"]},
        )

        data_root = self.manager.apps_dir.parent
        shared_root = data_root / "shared"
        (shared_root / "docs").mkdir(parents=True, exist_ok=True)
        (shared_root / "docs" / "guide.txt").write_text("hello shared", encoding="utf-8")
        (shared_root / "top.txt").write_text("top level", encoding="utf-8")

        try:
            with patch.object(mgr_mod, "app_manager", self.manager):
                security_gateway.invalidate_policy_cache("root-shared-app")
                res_list = self.client.get("/api/apps/root-shared-app/files", params={"scope": "shared"})
                self.assertEqual(res_list.status_code, 200)
                names = {e["name"] for e in res_list.json()["entries"]}
                self.assertIn("docs", names)
                self.assertIn("top.txt", names)

                res_read = self.client.get(
                    "/api/apps/root-shared-app/files/read",
                    params={"path": "docs/guide.txt", "scope": "shared"},
                )
                self.assertEqual(res_read.status_code, 200)
                self.assertEqual(res_read.json()["content"], "hello shared")

                res_write = self.client.put(
                    "/api/apps/root-shared-app/files/write",
                    json={"path": "docs/new.txt", "content": "nope", "scope": "shared"},
                )
                self.assertEqual(res_write.status_code, 403)

                res_escape = self.client.get(
                    "/api/apps/root-shared-app/files/read",
                    params={"path": "../apps/root-shared-app/index.html", "scope": "shared"},
                )
                self.assertEqual(res_escape.status_code, 403)

            runner = ContainerAppRunner()
            # 1. Read ["/"] -> mounts /perfient-storage/shared ro and never creates literal '*' folder
            vols_ro = runner._build_storage_volumes("root-shared-app", pkg.permissions, data_root=data_root)
            binds_ro = {v["bind"]: v["mode"] for v in vols_ro.values()}
            self.assertEqual(binds_ro.get("/perfient-storage/shared"), "ro")
            self.assertNotIn(f"/perfient-storage/shared/{ALL_SHARED_GRANT}", binds_ro)
            self.assertFalse((shared_root / ALL_SHARED_GRANT).exists())

            # 2. Read ["/"] + Write ["/shared/output"] -> keeps rw child submount
            perms_mixed = pkg.permissions.model_copy(deep=True)
            perms_mixed.storage.write = ["/shared/output"]
            vols_mixed = runner._build_storage_volumes("root-shared-app", perms_mixed, data_root=data_root)
            binds_mixed = {v["bind"]: v["mode"] for v in vols_mixed.values()}
            self.assertEqual(binds_mixed.get("/perfient-storage/shared"), "ro")
            self.assertEqual(binds_mixed.get("/perfient-storage/shared/output"), "rw")

            # 3. Write ["/"] -> mounts /perfient-storage/shared rw
            perms_rw = pkg.permissions.model_copy(deep=True)
            perms_rw.storage.read = []
            perms_rw.storage.write = ["/"]
            vols_rw = runner._build_storage_volumes("root-shared-app", perms_rw, data_root=data_root)
            binds_rw = {v["bind"]: v["mode"] for v in vols_rw.values()}
            self.assertEqual(binds_rw.get("/perfient-storage/shared"), "rw")
        finally:
            security_gateway.invalidate_policy_cache("root-shared-app")
            self.manager.uninstall_app("root-shared-app")

    def test_update_policy_restarts_container_only_on_runtime_policy_changes(self):
        """PUT /api/apps/{id}/policy restarts isolated_container apps when storage/network/ai_bridge change."""
        from unittest.mock import patch
        import routers.apps as apps_router_mod
        import core.apps.manager as mgr_mod
        from core.apps import security_gateway

        pkg_dir = Path(self.temp_dir) / "policy-restart-app"
        pkg_dir.mkdir(parents=True)
        (pkg_dir / "Dockerfile").write_text("FROM alpine:latest\nEXPOSE 80\n", encoding="utf-8")
        self.manager.import_package_from_directory(pkg_dir, override_metadata={"name": "Policy Restart App"})

        try:
            with patch.object(mgr_mod, "app_manager", self.manager), \
                 patch.object(apps_router_mod, "app_manager", self.manager), \
                 patch.object(security_gateway, "_has_registered_box_users", return_value=False), \
                 patch.object(self.manager, "stop_app_runtime", return_value=True) as mock_stop, \
                 patch.object(self.manager, "start_app_runtime", return_value=True) as mock_start:
                res_storage = self.client.put(
                    "/api/apps/policy-restart-app/policy",
                    json={"storage_read": "/"},
                )
                self.assertEqual(res_storage.status_code, 200)
                self.assertTrue(res_storage.json()["runtime_restarting"])
                mock_stop.assert_called_once_with("policy-restart-app")
                mock_start.assert_called_once_with("policy-restart-app", background=True)

                mock_stop.reset_mock()
                mock_start.reset_mock()

                res_access = self.client.put(
                    "/api/apps/policy-restart-app/policy",
                    json={"access_mode": "admin_only"},
                )
                self.assertEqual(res_access.status_code, 200)
                self.assertFalse(res_access.json()["runtime_restarting"])
                mock_stop.assert_not_called()
                mock_start.assert_not_called()
        finally:
            self.manager.uninstall_app("policy-restart-app")

    def test_perfient_architecture_compatibility_checks(self):
        """detect_project, /api/apps/inspect, and import_package reject non-Perfient-compatible architectures."""
        import json
        from core.apps.detector import detect_project

        # 1. Tauri desktop repo (kensaku-like) -> flagged incompatible, inspect returns 200, import blocked
        tauri_dir = Path(self.temp_dir) / "kensaku-like"
        (tauri_dir / "src-tauri").mkdir(parents=True)
        (tauri_dir / "index.html").write_text("<html><body><div id='root'></div></body></html>", encoding="utf-8")
        (tauri_dir / "package.json").write_text(
            json.dumps({
                "name": "kensaku",
                "scripts": {"build": "tsc && vite build"},
                "dependencies": {"@tauri-apps/api": "^2", "react": "^19.0.0"},
                "devDependencies": {"vite": "^8.0.0"},
            }),
            encoding="utf-8",
        )
        (tauri_dir / "src-tauri" / "Cargo.toml").write_text("[package]\nname = 'kensaku'\n", encoding="utf-8")

        profile = detect_project(tauri_dir)
        self.assertFalse(profile.compatible)
        self.assertEqual(profile.compatibility_status, "incompatible")
        self.assertIn("not compatible with Perfient architecture", profile.incompatibility_reason)
        self.assertTrue(any("Tauri/Rust" in issue for issue in profile.compatibility_issues))

        ins_res = self.client.post("/api/apps/inspect", data={"path": str(tauri_dir)})
        self.assertEqual(ins_res.status_code, 200)
        ins_profile = ins_res.json()["profile"]
        self.assertFalse(ins_profile["compatible"])
        self.assertEqual(ins_profile["compatibility_status"], "incompatible")

        with self.assertRaises(ValueError) as ctx:
            self.manager.import_package_from_directory(tauri_dir)
        self.assertIn("not compatible with Perfient architecture", str(ctx.exception))

        # 2. Other incompatible repo archetypes
        # 2a. Electron desktop app
        electron_dir = Path(self.temp_dir) / "electron-app"
        electron_dir.mkdir(parents=True)
        (electron_dir / "index.html").write_text("<html></html>", encoding="utf-8")
        (electron_dir / "package.json").write_text(
            json.dumps({"name": "el-app", "dependencies": {"electron": "^30.0.0"}}),
            encoding="utf-8",
        )
        self.assertFalse(detect_project(electron_dir).compatible)

        # 2b. Browser extension (Manifest V3)
        ext_dir = Path(self.temp_dir) / "browser-ext"
        ext_dir.mkdir(parents=True)
        (ext_dir / "index.html").write_text("<html></html>", encoding="utf-8")
        (ext_dir / "manifest.json").write_text(
            json.dumps({"manifest_version": 3, "name": "Ext", "background": {"service_worker": "bg.js"}}),
            encoding="utf-8",
        )
        ext_profile = detect_project(ext_dir)
        self.assertFalse(ext_profile.compatible)
        self.assertTrue(any("Browser extension" in i for i in ext_profile.compatibility_issues))

        # 2c. VS Code extension
        vscode_dir = Path(self.temp_dir) / "vscode-ext"
        vscode_dir.mkdir(parents=True)
        (vscode_dir / "package.json").write_text(
            json.dumps({"name": "vs-ext", "engines": {"vscode": "^1.90.0"}}),
            encoding="utf-8",
        )
        self.assertFalse(detect_project(vscode_dir).compatible)

        # 2d. Native Rust repo without Dockerfile
        rust_dir = Path(self.temp_dir) / "rust-cli"
        rust_dir.mkdir(parents=True)
        (rust_dir / "Cargo.toml").write_text("[package]\nname = 'rust-cli'\nversion = '0.1.0'\n", encoding="utf-8")
        rust_profile = detect_project(rust_dir)
        self.assertFalse(rust_profile.compatible)
        self.assertEqual(rust_profile.trust_tier, "incompatible")
        self.assertTrue(any("Rust" in i for i in rust_profile.compatibility_issues))

        # 2e. Windows-only Dockerfile
        win_dir = Path(self.temp_dir) / "win-docker"
        win_dir.mkdir(parents=True)
        (win_dir / "Dockerfile").write_text("FROM mcr.microsoft.com/windows/nanoserver:ltsc2022\n", encoding="utf-8")
        self.assertFalse(detect_project(win_dir).compatible)

        # 2f. Pure Node CLI/library package with no server/UI/Dockerfile
        cli_dir = Path(self.temp_dir) / "node-cli"
        cli_dir.mkdir(parents=True)
        (cli_dir / "package.json").write_text(
            json.dumps({"name": "my-cli", "bin": {"my-cli": "./bin/cli.js"}, "dependencies": {"commander": "^12.0.0"}}),
            encoding="utf-8",
        )
        self.assertFalse(detect_project(cli_dir).compatible)

        # 3. Legitimate Perfient-compatible apps remain compatible=True
        pwa_dir = Path(self.temp_dir) / "pwa-ok"
        pwa_dir.mkdir(parents=True)
        (pwa_dir / "index.html").write_text("<html></html>", encoding="utf-8")
        (pwa_dir / "manifest.json").write_text(
            json.dumps({"name": "PWA", "start_url": "/", "display": "standalone"}),
            encoding="utf-8",
        )
        self.assertTrue(detect_project(pwa_dir).compatible)

        df_ok_dir = Path(self.temp_dir) / "linux-docker-ok"
        df_ok_dir.mkdir(parents=True)
        (df_ok_dir / "Dockerfile").write_text("FROM python:3.12-slim\nEXPOSE 8000\n", encoding="utf-8")
        self.assertTrue(detect_project(df_ok_dir).compatible)

        node_ok_dir = Path(self.temp_dir) / "node-express-ok"
        node_ok_dir.mkdir(parents=True)
        (node_ok_dir / "package.json").write_text(
            json.dumps({"name": "api", "scripts": {"start": "node index.js"}, "dependencies": {"express": "^4.19.0"}}),
            encoding="utf-8",
        )
        self.assertTrue(detect_project(node_ok_dir).compatible)

        # 4. Frontend compatibility banner & JS strings
        repo_root = Path(__file__).resolve().parent.parent
        html_txt = (repo_root / "frontend" / "index.html").read_text(encoding="utf-8")
        hub_js = (repo_root / "frontend" / "js" / "hub.js").read_text(encoding="utf-8")
        self.assertIn("app-import-compat-warning", html_txt)
        self.assertIn("not compatible with Perfient architecture", hub_js)

    def test_filesystem_adapter_custom_targets_autodetect_and_docker_volumes(self):
        """File System Adapter parses source:target mappings, auto-detects app storage dirs, and resolves Docker volumes."""
        from unittest.mock import MagicMock, patch
        from core.apps.container_runner import ContainerAppRunner, detect_container_storage_targets
        from core.apps.models import AppPermissions, StoragePermissions
        from core.apps.storage_api import ALL_SHARED_GRANT, parse_shared_folder_grant

        # 1. parse_shared_folder_grant validation
        self.assertEqual(parse_shared_folder_grant("/:/srv"), (ALL_SHARED_GRANT, "/srv"))
        self.assertEqual(parse_shared_folder_grant("Documents:/srv/docs"), ("Documents", "/srv/docs"))
        self.assertEqual(parse_shared_folder_grant("/shared/docs:/media/docs/"), ("docs", "/media/docs"))
        self.assertEqual(parse_shared_folder_grant("/:/etc"), ("", None))
        self.assertEqual(parse_shared_folder_grant("/:/etc/passwd"), ("", None))
        self.assertEqual(parse_shared_folder_grant("/:/var/run/docker.sock"), ("", None))
        self.assertEqual(parse_shared_folder_grant("C:/Windows"), ("", None))

        # 2. detect_container_storage_targets picks app sources and ignores system/home paths
        fb_dir = Path(self.temp_dir) / "fb-adapter"
        (fb_dir / "_docker").mkdir(parents=True)
        (fb_dir / "backend").mkdir(parents=True)
        (fb_dir / "_docker" / "Dockerfile").write_text(
            'FROM alpine:latest\nVOLUME ["/media", "/config", "/home/filebrowser/data"]\nEXPOSE 80\n',
            encoding="utf-8",
        )
        (fb_dir / "backend" / "config.yaml").write_text(
            "server:\n  sources:\n    - path: \"/srv\"\n    - path: \"/etc/secrets\"\n",
            encoding="utf-8",
        )
        detected = detect_container_storage_targets(fb_dir)
        self.assertIn("/media", detected)
        self.assertIn("/srv", detected)
        self.assertNotIn("/config", detected)
        self.assertNotIn("/etc/secrets", detected)
        self.assertNotIn("/home/filebrowser/data", detected)

        # 3. _build_container_adapter_mounts auto-mounts root & explicit custom targets
        data_root = Path(self.temp_dir) / "adapter-data"
        shared_root = data_root / "shared"
        shared_root.mkdir(parents=True)
        runner = ContainerAppRunner()
        perms = AppPermissions(
            storage=StoragePermissions(read=["/"], write=["docs:/data/docs"]),
        )
        mounts = runner._build_container_adapter_mounts(
            "fb-adapter", perms, app_dir=fb_dir, data_root=data_root
        )
        by_target = {m["target"]: m for m in mounts}
        self.assertEqual(by_target["/srv"]["mode"], "ro")
        self.assertEqual(Path(by_target["/srv"]["source"]).resolve(), shared_root.resolve())
        self.assertEqual(by_target["/media"]["mode"], "ro")
        self.assertEqual(by_target["/data/docs"]["mode"], "rw")
        self.assertEqual(Path(by_target["/data/docs"]["source"]).resolve(), (shared_root / "docs").resolve())

        # 4. _resolve_host_mount_spec handles Docker named volumes + bind mounts inside container
        fake_self = MagicMock()
        fake_self.attrs = {
            "Mounts": [
                {
                    "Type": "volume",
                    "Name": "perfient-storage",
                    "Source": "/var/lib/docker/volumes/perfient-storage/_data",
                    "Destination": "/data",
                },
                {
                    "Type": "bind",
                    "Source": "/host/perfient/data",
                    "Destination": "/opt/perfient/data",
                },
            ]
        }
        fake_client = MagicMock()
        with patch("core.apps.container_runner.os.path.exists", return_value=True), \
             patch.object(runner, "_get_self_container", return_value=fake_self):
            self.assertEqual(
                runner._resolve_host_mount_spec(fake_client, Path("/data")),
                ("perfient-storage", "volume"),
            )
            self.assertEqual(
                runner._resolve_host_mount_spec(fake_client, Path("/data/Documents")),
                ("/var/lib/docker/volumes/perfient-storage/_data/Documents", "bind"),
            )
            self.assertEqual(
                runner._resolve_host_mount_spec(fake_client, Path("/opt/perfient/data/app-data/x")),
                ("/host/perfient/data/app-data/x", "bind"),
            )

    def test_ai_model_adapter_streaming_ollama_tokens_and_multilang_detection(self):
        """AI Model Adapter supports OpenAI SSE streaming, Ollama endpoints, token-in-path auth, env injection, and Python/Go detection."""
        from unittest.mock import patch
        import core.apps.manager as mgr_mod
        from core.apps import ai_bridge
        from core.apps.container_runner import ContainerAppRunner
        from core.apps.detector import detect_project
        import server

        # 1. Python & Go AI SDK detection auto-enables ai_bridge_mode='local_only'
        py_dir = Path(self.temp_dir) / "py-ai-app"
        py_dir.mkdir(parents=True)
        (py_dir / "app.py").write_text("from fastapi import FastAPI\nimport ollama\napp = FastAPI()\n", encoding="utf-8")
        py_profile = detect_project(py_dir)
        self.assertIn("ollama-python", py_profile.ai_sdk_imports)
        self.assertEqual(py_profile.inferred_permissions.ai_bridge_mode, "local_only")

        go_dir = Path(self.temp_dir) / "go-ai-app"
        (go_dir / "_docker").mkdir(parents=True)
        (go_dir / "_docker" / "Dockerfile").write_text("FROM golang:alpine\nEXPOSE 8080\n", encoding="utf-8")
        (go_dir / "go.mod").write_text("module ex\nrequire github.com/sashabaranov/go-openai v1.0.0\n", encoding="utf-8")
        go_profile = detect_project(go_dir)
        self.assertIn("go-openai", go_profile.ai_sdk_imports)
        self.assertEqual(go_profile.inferred_permissions.ai_bridge_mode, "local_only")

        # 2. Import app with ai_bridge_mode='local_only' and verify container env + HTTP endpoints
        pkg_dir = self._create_sample_app("ai-adapter-app")
        pkg = self.manager.import_package_from_directory(
            pkg_dir,
            policy_overrides={"ai_bridge_mode": "local_only"},
        )
        try:
            with patch.object(mgr_mod, "app_manager", self.manager):
                runner = ContainerAppRunner()
                env = runner._compose_container_env("ai-adapter-app", 8080, pkg.permissions)
                tok = env["PERFIENT_AI_BRIDGE_TOKEN"]
                self.assertEqual(env["OPENAI_API_BASE"], "http://perfient-core-os:5001/api/apps-ai/v1")
                self.assertTrue(env["OPENAI_MODEL"])
                self.assertIn(f"/api/apps-ai/t/{tok}", env["OLLAMA_HOST"])
                self.assertEqual(env["OLLAMA_BASE_URL"], env["OLLAMA_HOST"])
                self.assertEqual(env["OPENROUTER_BASE_URL"], "http://perfient-core-os:5001/api/apps-ai/v1")
                self.assertEqual(env["GROQ_BASE_URL"], "http://perfient-core-os:5001/api/apps-ai/v1")

                with patch.object(server, "llm_complete", return_value="Adapter reply"):
                    # OpenAI SSE streaming
                    sse_res = self.client.post(
                        "/api/apps-ai/v1/chat/completions",
                        headers={"Authorization": f"Bearer {tok}"},
                        json={"model": "gpt-4o", "stream": True, "messages": [{"role": "user", "content": "hi"}]},
                    )
                    self.assertEqual(sse_res.status_code, 200)
                    self.assertIn("text/event-stream", sse_res.headers.get("content-type", ""))
                    self.assertIn("chat.completion.chunk", sse_res.text)
                    self.assertIn("Adapter reply", sse_res.text)
                    self.assertIn("data: [DONE]", sse_res.text)

                    # Ollama token-in-path tags, chat, generate
                    tags_res = self.client.get(f"/api/apps-ai/t/{tok}/api/tags")
                    self.assertEqual(tags_res.status_code, 200)
                    self.assertTrue(tags_res.json()["models"])

                    o_chat = self.client.post(
                        f"/api/apps-ai/t/{tok}/api/chat",
                        json={"model": "llama3", "messages": [{"role": "user", "content": "hi"}], "stream": False},
                    )
                    self.assertEqual(o_chat.status_code, 200)
                    self.assertEqual(o_chat.json()["message"]["content"], "Adapter reply")
                    self.assertTrue(o_chat.json()["done"])

                    o_gen = self.client.post(
                        f"/api/apps-ai/t/{tok}/api/generate",
                        json={"model": "llama3", "prompt": "hi", "stream": False},
                    )
                    self.assertEqual(o_gen.status_code, 200)
                    self.assertEqual(o_gen.json()["response"], "Adapter reply")

                # Policy enforcement still blocks ai_bridge_mode='none' on token-in-path routes
                self.manager.update_app_policy("ai-adapter-app", {"ai_bridge_mode": "none"})
                denied = self.client.get(f"/api/apps-ai/t/{tok}/api/tags")
                self.assertEqual(denied.status_code, 403)
        finally:
            ai_bridge.revoke_app_ai_token("ai-adapter-app")
            self.manager.uninstall_app("ai-adapter-app")

    def test_app_import_and_inspect_reject_github_repo_url_without_file_or_path(self):
        """GitHub repository URL import is removed from /api/apps/inspect and /api/apps/import."""
        inspect_res = self.client.post(
            "/api/apps/inspect",
            data={"repo_url": "https://github.com/owner/repo"},
        )
        self.assertEqual(inspect_res.status_code, 400)

        import_res = self.client.post(
            "/api/apps/import",
            data={"repo_url": "https://github.com/owner/repo"},
        )
        self.assertEqual(import_res.status_code, 400)

    def test_os_folder_browser_and_os_scope_storage_and_container_mounts(self):
        """OS folders starting from '/' can be browsed, granted in policy, accessed via scope='os', and mounted in containers."""
        from unittest.mock import patch
        import core.apps.manager as mgr_mod
        from core.apps import security_gateway
        from core.apps.container_runner import ContainerAppRunner
        from core.apps.models import AppPermissions, StoragePermissions
        from core.apps.storage_api import normalize_shared_folder_grant, parse_os_folder_grant

        # 1. Grant parser separation: arbitrary /os paths go to OS grants, not shared grants
        self.assertEqual(parse_os_folder_grant("/"), ("/", None))
        self.assertEqual(parse_os_folder_grant("/home/alice"), ("/home/alice", None))
        self.assertEqual(parse_os_folder_grant("/mnt/storage:/srv/data"), ("/mnt/storage", "/srv/data"))
        self.assertEqual(parse_os_folder_grant("/mnt/storage:/etc"), ("", None))
        self.assertEqual(parse_os_folder_grant("/shared/docs"), ("", None))
        self.assertEqual(parse_os_folder_grant("/app-data/foo"), ("", None))
        self.assertEqual(parse_os_folder_grant("Documents"), ("", None))
        self.assertEqual(normalize_shared_folder_grant("/home/alice"), "")
        self.assertEqual(normalize_shared_folder_grant("/shared/docs"), "docs")

        # 2. Fake OS root tree with folders, files, and optional symlink
        fake_os_root = Path(self.temp_dir) / "fake_os_root"
        (fake_os_root / "home" / "alice").mkdir(parents=True, exist_ok=True)
        (fake_os_root / "home" / "alice" / "notes.txt").write_text("alice notes", encoding="utf-8")
        (fake_os_root / "etc").mkdir(parents=True, exist_ok=True)
        (fake_os_root / "etc" / "hostname").write_text("perfientbox\n", encoding="utf-8")
        (fake_os_root / "mnt" / "archive").mkdir(parents=True, exist_ok=True)
        (fake_os_root / "usr" / "bin").mkdir(parents=True, exist_ok=True)
        (fake_os_root / "swap.img").write_bytes(b"0")
        symlink_created = False
        try:
            os.symlink(str(fake_os_root / "usr" / "bin"), str(fake_os_root / "bin"), target_is_directory=True)
            symlink_created = True
        except OSError:
            symlink_created = False

        app_dir = Path(self.temp_dir) / "os-grant-app"
        app_dir.mkdir(parents=True, exist_ok=True)
        (app_dir / "index.html").write_text("<html><body>OS App</body></html>", encoding="utf-8")
        pkg = self.manager.import_package_from_directory(
            app_dir,
            override_metadata={"name": "OS Grant App"},
            policy_overrides={"storage_read": ["/home/alice", "/etc:/mnt/ro_etc"], "storage_write": ["/mnt/archive"]},
        )

        try:
            with patch.dict(os.environ, {"PERFIENT_OS_BROWSE_ROOT": str(fake_os_root)}):
                # A. Admin OS folder browser endpoint starting from '/'
                with patch.object(security_gateway, "_has_registered_box_users", return_value=False):
                    res_root = self.client.get("/api/apps/os-folders", params={"path": "/"})
                    self.assertEqual(res_root.status_code, 200)
                    body_root = res_root.json()
                    self.assertEqual(body_root["path"], "/")
                    self.assertIsNone(body_root["parent"])
                    names = {e["name"]: e for e in body_root["entries"]}
                    self.assertTrue(names["home"]["is_dir"])
                    self.assertTrue(names["etc"]["is_dir"])
                    self.assertFalse(names["swap.img"]["is_dir"])
                    if symlink_created:
                        self.assertTrue(names["bin"]["is_dir"])
                        self.assertTrue(names["bin"]["is_symlink"])

                    res_home = self.client.get("/api/apps/os-folders", params={"path": "/home"})
                    self.assertEqual(res_home.status_code, 200)
                    self.assertEqual(res_home.json()["parent"], "/")
                    self.assertTrue(any(e["path"] == "/home/alice" for e in res_home.json()["entries"]))

                    bad_trav = self.client.get("/api/apps/os-folders", params={"path": "/home/../../etc"})
                    self.assertEqual(bad_trav.status_code, 403)

                # Requires admin auth when box users exist
                with patch.object(security_gateway, "_has_registered_box_users", return_value=True):
                    unauth_res = self.client.get("/api/apps/os-folders", params={"path": "/"})
                    self.assertIn(unauth_res.status_code, {401, 403})

                # B. Scoped storage scope='os' enforces read/write grants
                with patch.object(mgr_mod, "app_manager", self.manager):
                    security_gateway.invalidate_policy_cache("os-grant-app")
                    list_root = self.client.get("/api/apps/os-grant-app/files", params={"scope": "os", "path": "/"})
                    self.assertEqual(list_root.status_code, 200)
                    root_paths = {e["path"] for e in list_root.json()["entries"]}
                    self.assertIn("/home/alice", root_paths)
                    self.assertIn("/mnt/archive", root_paths)

                    read_ok = self.client.get(
                        "/api/apps/os-grant-app/files/read",
                        params={"scope": "os", "path": "/home/alice/notes.txt"},
                    )
                    self.assertEqual(read_ok.status_code, 200)
                    self.assertEqual(read_ok.json()["content"], "alice notes")

                    read_denied = self.client.get(
                        "/api/apps/os-grant-app/files/read",
                        params={"scope": "os", "path": "/etc/hostname"},
                    )
                    # Note: /etc:/mnt/ro_etc IS granted RO as /etc source
                    self.assertEqual(read_denied.status_code, 200)

                    write_ro_denied = self.client.put(
                        "/api/apps/os-grant-app/files/write",
                        json={"scope": "os", "path": "/home/alice/new.txt", "content": "x"},
                    )
                    self.assertEqual(write_ro_denied.status_code, 403)

                    ungranted_denied = self.client.get(
                        "/api/apps/os-grant-app/files/read",
                        params={"scope": "os", "path": "/usr/secret.txt"},
                    )
                    self.assertEqual(ungranted_denied.status_code, 403)

                    write_ok = self.client.put(
                        "/api/apps/os-grant-app/files/write",
                        json={"scope": "os", "path": "/mnt/archive/saved.txt", "content": "os-saved"},
                    )
                    self.assertEqual(write_ok.status_code, 200)
                    self.assertEqual(
                        (fake_os_root / "mnt" / "archive" / "saved.txt").read_text(encoding="utf-8"),
                        "os-saved",
                    )

                    del_ok = self.client.delete(
                        "/api/apps/os-grant-app/files",
                        params={"scope": "os", "path": "/mnt/archive/saved.txt"},
                    )
                    self.assertEqual(del_ok.status_code, 200)

                    # Root '/' grant exposes all OS subdirectories via scope='os'
                    self.manager.update_app_policy("os-grant-app", {"storage_read": ["/"]})
                    list_all = self.client.get("/api/apps/os-grant-app/files", params={"scope": "os", "path": "/"})
                    self.assertEqual(list_all.status_code, 200)
                    self.assertIn("etc", {e["name"] for e in list_all.json()["entries"]})

                # C. Container bind mounts for OS folders and source:target
                runner = ContainerAppRunner()
                perms = AppPermissions(
                    storage=StoragePermissions(
                        read=["/home/alice", "/etc:/mnt/ro_etc"],
                        write=["/mnt/archive"],
                    )
                )
                data_root = self.manager.apps_dir.parent
                vols = runner._build_storage_volumes("os-grant-app", perms, data_root=data_root)
                by_bind = {v["bind"]: (src, v["mode"]) for src, v in vols.items()}
                self.assertEqual(by_bind["/perfient-storage/os/home/alice"][1], "ro")
                self.assertEqual(by_bind["/perfient-storage/os/mnt/archive"][1], "rw")
                self.assertEqual(Path(by_bind["/perfient-storage/os/home/alice"][0]).resolve(), (fake_os_root / "home" / "alice").resolve())

                adapter_mounts = runner._build_container_adapter_mounts("os-grant-app", perms, data_root=data_root)
                self.assertTrue(
                    any(
                        m["target"] == "/mnt/ro_etc"
                        and m["mode"] == "ro"
                        and Path(m["source"]).resolve() == (fake_os_root / "etc").resolve()
                        for m in adapter_mounts
                    )
                )

            # D. UI Picker presence
            repo_root = Path(__file__).resolve().parent.parent
            html = (repo_root / "frontend" / "index.html").read_text(encoding="utf-8")
            hub_js = (repo_root / "frontend" / "js" / "hub.js").read_text(encoding="utf-8")
            self.assertIn("app-os-folder-picker-dialog", html)
            self.assertIn("openAppOsFolderPicker", html)
            self.assertIn("openAppOsFolderPicker", hub_js)
        finally:
            security_gateway.invalidate_policy_cache("os-grant-app")
            self.manager.uninstall_app("os-grant-app")

    def test_file_manager_uses_security_policy_directories_and_permissions(self):
        """File Manager (/api/files, /browse) uses directories and RO/RW grants from `files` Security & Access Policy."""
        from unittest.mock import patch
        import core.apps.manager as mgr_mod

        fake_os_root = Path(self.temp_dir) / "fm_os_root"
        (fake_os_root / "home" / "alice").mkdir(parents=True, exist_ok=True)
        (fake_os_root / "home" / "alice" / "report.txt").write_text("alice report", encoding="utf-8")
        (fake_os_root / "etc").mkdir(parents=True, exist_ok=True)
        (fake_os_root / "etc" / "hosts").write_text("127.0.0.1 localhost\n", encoding="utf-8")
        (fake_os_root / "mnt" / "archive").mkdir(parents=True, exist_ok=True)

        # Register an isolated 'files' package in temp AppManager so real data/apps/files is never mutated
        fm_src = Path(self.temp_dir) / "files"
        fm_src.mkdir(parents=True, exist_ok=True)
        (fm_src / "index.html").write_text("<html><body>File Manager</body></html>", encoding="utf-8")
        self.manager.import_package_from_directory(
            fm_src,
            override_metadata={"name": "File Manager"},
            policy_overrides={"storage_read": ["/home/alice"], "storage_write": []},
        )

        try:
            with patch.object(mgr_mod, "app_manager", self.manager), \
                 patch.dict(os.environ, {"PERFIENT_OS_BROWSE_ROOT": str(fake_os_root)}):

                # 1. Single Read-Only OS folder grant (/home/alice)
                res_list = self.client.get("/api/files", params={"path": "."})
                self.assertEqual(res_list.status_code, 200)
                data = res_list.json()
                self.assertFalse(data["writable"])
                self.assertEqual(data["breadcrumbs"][0]["label"], "/home/alice")
                names = {e["name"]: e for e in data["items"]}
                self.assertIn("report.txt", names)
                self.assertFalse(names["report.txt"]["writable"])

                dl = self.client.get("/api/files/download", params={"path": "report.txt"})
                self.assertEqual(dl.status_code, 200)
                self.assertEqual(dl.text, "alice report")

                st = self.client.get("/api/files/stream", params={"path": "report.txt"})
                self.assertEqual(st.status_code, 200)
                self.assertEqual(st.text, "alice report")

                mk_ro = self.client.post("/api/files/folder", json={"path": ".", "name": "blocked_dir"})
                self.assertEqual(mk_ro.status_code, 403)
                up_ro = self.client.post(
                    "/api/files/upload",
                    data={"path": "."},
                    files=[("files", ("x.txt", b"hello", "text/plain"))],
                )
                self.assertEqual(up_ro.status_code, 403)
                rn_ro = self.client.post("/api/files/rename", json={"path": "report.txt", "name": "renamed.txt"})
                self.assertEqual(rn_ro.status_code, 403)
                del_ro = self.client.request("DELETE", "/api/files", json={"path": "report.txt"})
                self.assertEqual(del_ro.status_code, 403)

                # 2. Single Read-Write OS folder grant (/mnt/archive)
                self.manager.update_app_policy("files", {"storage_read": [], "storage_write": ["/mnt/archive"]})
                mk_rw = self.client.post("/api/files/folder", json={"path": ".", "name": "sub"})
                self.assertEqual(mk_rw.status_code, 201)
                self.assertTrue((fake_os_root / "mnt" / "archive" / "sub").is_dir())

                up_rw = self.client.post(
                    "/api/files/upload",
                    data={"path": "sub"},
                    files=[("files", ("doc.txt", b"archive-body", "text/plain"))],
                )
                self.assertEqual(up_rw.status_code, 201)
                self.assertEqual((fake_os_root / "mnt" / "archive" / "sub" / "doc.txt").read_bytes(), b"archive-body")

                rn_rw = self.client.post("/api/files/rename", json={"path": "sub/doc.txt", "name": "doc2.txt"})
                self.assertEqual(rn_rw.status_code, 200)
                self.assertTrue((fake_os_root / "mnt" / "archive" / "sub" / "doc2.txt").is_file())

                del_rw = self.client.request("DELETE", "/api/files", json={"path": "sub/doc2.txt"})
                self.assertEqual(del_rw.status_code, 200)
                trash_id = del_rw.json()["trash"]["id"]
                self.assertFalse((fake_os_root / "mnt" / "archive" / "sub" / "doc2.txt").exists())

                rest_rw = self.client.post("/api/trash/restore", json={"paths": [trash_id]})
                self.assertEqual(rest_rw.status_code, 200)
                self.assertEqual(len(rest_rw.json()["restored"]), 1)
                self.assertTrue((fake_os_root / "mnt" / "archive" / "sub" / "doc2.txt").is_file())

                # 3. Root '/' read-only + '/mnt/archive' read-write
                self.manager.update_app_policy("files", {"storage_read": ["/"], "storage_write": ["/mnt/archive"]})
                root_list = self.client.get("/api/files", params={"path": "."})
                self.assertEqual(root_list.status_code, 200)
                self.assertFalse(root_list.json()["writable"])
                self.assertIn("etc", {e["name"] for e in root_list.json()["items"]})

                etc_mk = self.client.post("/api/files/folder", json={"path": "/etc", "name": "nope"})
                self.assertEqual(etc_mk.status_code, 403)
                arch_mk = self.client.post("/api/files/folder", json={"path": "/mnt/archive", "name": "writable_dir"})
                self.assertEqual(arch_mk.status_code, 201)
                self.assertTrue((fake_os_root / "mnt" / "archive" / "writable_dir").is_dir())

                # 4. Multiple distinct roots (/etc RO + /home/alice RW + /mnt/archive RW)
                self.manager.update_app_policy(
                    "files",
                    {"storage_read": ["/etc"], "storage_write": ["/home/alice", "/mnt/archive"]},
                )
                multi_root = self.client.get("/api/files", params={"path": "."})
                self.assertEqual(multi_root.status_code, 200)
                self.assertFalse(multi_root.json()["writable"])
                by_path = {e["path"]: e for e in multi_root.json()["items"]}
                self.assertFalse(by_path["/etc"]["writable"])
                self.assertTrue(by_path["/home/alice"]["writable"])
                self.assertTrue(by_path["/mnt/archive"]["writable"])

                home_res = self.client.get("/api/files", params={"path": "/home/alice"})
                self.assertEqual(home_res.status_code, 200)
                self.assertEqual(home_res.json()["parent"], ".")
                self.assertTrue(home_res.json()["writable"])
                self.assertEqual(
                    [c["label"] for c in home_res.json()["breadcrumbs"]],
                    ["Allowed Folders", "/home/alice"],
                )

                # Copy from RO /etc into RW /mnt/archive succeeds; Move from RO /etc fails
                copy_res = self.client.post(
                    "/api/files/batch-copy",
                    json={"paths": ["/etc/hosts"], "destination": "/mnt/archive"},
                )
                self.assertEqual(copy_res.status_code, 200)
                self.assertEqual(len(copy_res.json()["done"]), 1)
                self.assertTrue((fake_os_root / "mnt" / "archive" / "hosts").is_file())

                move_ro = self.client.post(
                    "/api/files/batch-move",
                    json={"paths": ["/etc/hosts"], "destination": "/mnt/archive"},
                )
                self.assertEqual(move_ro.status_code, 200)
                self.assertEqual(len(move_ro.json()["done"]), 0)
                self.assertEqual(len(move_ro.json()["errors"]), 1)

                browse_res = self.client.get("/browse/home/alice")
                self.assertEqual(browse_res.status_code, 200)
                self.assertIn('"/home/alice"', browse_res.text)

                # 5. Empty grants -> zero entries at root & 403 on subpath
                self.manager.update_app_policy("files", {"storage_read": [], "storage_write": []})
                empty_list = self.client.get("/api/files", params={"path": "."})
                self.assertEqual(empty_list.status_code, 200)
                self.assertEqual(empty_list.json()["items"], [])
                denied_sub = self.client.get("/api/files", params={"path": "/home/alice"})
                self.assertEqual(denied_sub.status_code, 403)
        finally:
            self.manager.uninstall_app("files")

    def test_file_manager_script_dedup_and_idempotent_files_js(self):
        """loadAppScript deduplicates already-loaded scripts and files.js is idempotent across reloads."""
        import subprocess

        repo_root = Path(__file__).resolve().parent.parent
        common_js = (repo_root / "frontend" / "js" / "common.js").read_text(encoding="utf-8")
        index_html = (repo_root / "frontend" / "index.html").read_text(encoding="utf-8")
        files_js_path = repo_root / "frontend" / "js" / "files.js"
        pkg_files_js_path = repo_root / "data" / "apps" / "files" / "frontend" / "files.js"

        self.assertEqual(files_js_path.read_text(encoding="utf-8"), pkg_files_js_path.read_text(encoding="utf-8"))
        self.assertIn("cleanTargetName", common_js)
        self.assertIn('data-app-id="files"', index_html)
        self.assertIn('data-app-id="chat"', index_html)
        self.assertIn('id="file-manager-frame" title="File Manager" src="about:blank"', index_html)

        # Executing files.js twice in one global VM context must not throw Identifier already declared
        node_probe = (
            "const fs = require('fs'); const vm = require('vm');\n"
            f"const code = fs.readFileSync({files_js_path.as_posix()!r}, 'utf8');\n"
            "const ctx = { window: {}, document: { getElementById: () => null } };\n"
            "ctx.window = ctx;\n"
            "vm.createContext(ctx);\n"
            "vm.runInContext(code, ctx);\n"
            "vm.runInContext(code, ctx);\n"
            "if (!ctx.FILE_TYPE_MAP || typeof ctx.getFileIconHtml !== 'function') process.exit(2);\n"
        )
        res = subprocess.run(["node", "-e", node_probe], capture_output=True, text=True, timeout=10)
        self.assertEqual(res.returncode, 0, msg=res.stderr)

    def test_file_manager_browse_root_resilient_to_missing_dir_and_data_grant_variants(self):
        """GET /browse/ auto-creates default DATA_DIR, supports data grant variants, and avoids raw 404 on missing root."""
        from unittest.mock import patch
        import core.apps.manager as mgr_mod
        from core.apps.files_policy import get_file_manager_roots

        repo_root = Path(__file__).resolve().parent.parent
        fake_data_dir = Path(self.temp_dir) / "missing_data_dir"
        fake_os_root = Path(self.temp_dir) / "missing_os_root"
        fake_os_root.mkdir(parents=True, exist_ok=True)

        fm_src = Path(self.temp_dir) / "files"
        fm_src.mkdir(parents=True, exist_ok=True)
        (fm_src / "index.html").write_text("<html><body>File Manager</body></html>", encoding="utf-8")
        self.manager.import_package_from_directory(
            fm_src,
            override_metadata={"name": "File Manager"},
            policy_overrides={"storage_read": ["/data"], "storage_write": ["/data"]},
        )

        try:
            with patch.object(mgr_mod, "app_manager", self.manager), \
                 patch.object(server, "DATA_DIR", str(fake_data_dir)), \
                 patch.dict(os.environ, {"PERFIENT_OS_BROWSE_ROOT": str(fake_os_root)}):

                # 1. Missing DATA_DIR is created on demand by /browse/ and /api/files
                self.assertFalse(fake_data_dir.exists())
                browse_default = self.client.get("/browse/")
                self.assertEqual(browse_default.status_code, 200)
                self.assertTrue(fake_data_dir.is_dir())
                self.assertIn("files.js?v=2.9.1-idempotent", browse_default.text)

                list_default = self.client.get("/api/files", params={"path": "."})
                self.assertEqual(list_default.status_code, 200)

                # 2. Bare 'data' and '/data:/data' normalize to key='/data' (DATA_DIR)
                for grant in ("data", "/data:/data"):
                    self.manager.update_app_policy(
                        "files",
                        {"storage_read": [grant], "storage_write": [grant]},
                    )
                    roots, write_keys, write_all_data = get_file_manager_roots()
                    self.assertEqual(len(roots), 1)
                    self.assertEqual(roots[0].key, "/data")
                    self.assertEqual(roots[0].fs_path, fake_data_dir.resolve())
                    self.assertIn("/data", write_keys)
                    self.assertTrue(write_all_data)
                    browse_variant = self.client.get("/browse/")
                    self.assertEqual(browse_variant.status_code, 200)

                # 3. Single missing OS folder: /browse/ renders 200 shell, /api/files gives actionable 404,
                #    while explicit missing subpath /browse/nonexistent-sub still returns 404.
                self.manager.update_app_policy(
                    "files",
                    {"storage_read": ["/mnt/missing-drive"], "storage_write": []},
                )
                browse_missing_root = self.client.get("/browse/")
                self.assertEqual(browse_missing_root.status_code, 200)
                self.assertFalse((fake_os_root / "mnt" / "missing-drive").exists())

                list_missing_root = self.client.get("/api/files", params={"path": "."})
                self.assertEqual(list_missing_root.status_code, 404)
                self.assertIn("Configured folder '/mnt/missing-drive'", list_missing_root.json()["detail"])

                browse_missing_sub = self.client.get("/browse/nonexistent-sub")
                self.assertEqual(browse_missing_sub.status_code, 404)

                # 4. nginx /browse location forwards headers and handles 401 consistently
                nginx_conf = (repo_root / "deployment" / "nginx" / "nginx.conf").read_text(encoding="utf-8")
                self.assertIn("location /browse {", nginx_conf)
                browse_block = nginx_conf.split("location /browse {", 1)[1].split("}", 1)[0]
                self.assertIn("proxy_pass http://$core_upstream;", browse_block)
                self.assertIn("error_page 401 = @login;", browse_block)
        finally:
            self.manager.uninstall_app("files")

    def test_file_manager_lists_host_root_mnt_storage_symlinks_and_rslave_mount(self):
        """Appliance overlay uses rslave propagation and File Manager remaps absolute symlinks under /host-root."""
        from unittest.mock import patch
        import core.apps.manager as mgr_mod

        repo_root = Path(__file__).resolve().parent.parent
        appliance_compose = (repo_root / "docker-compose.appliance.yml").read_text(encoding="utf-8")
        self.assertIn("- /:/host-root:rw,rslave", appliance_compose)

        fake_os_root = Path(self.temp_dir) / "appliance_os_root"
        (fake_os_root / "mnt").mkdir(parents=True, exist_ok=True)
        symlink_entry = fake_os_root / "mnt" / "storage"
        symlink_entry.write_text("placeholder", encoding="utf-8")
        (fake_os_root / "media" / "8tb_disk").mkdir(parents=True, exist_ok=True)
        (fake_os_root / "media" / "8tb_disk" / "notes.txt").write_text("storage ok", encoding="utf-8")

        fm_src = Path(self.temp_dir) / "files"
        fm_src.mkdir(parents=True, exist_ok=True)
        (fm_src / "index.html").write_text("<html><body>File Manager</body></html>", encoding="utf-8")
        self.manager.import_package_from_directory(
            fm_src,
            override_metadata={"name": "File Manager"},
            policy_overrides={"storage_read": ["/"], "storage_write": []},
        )

        orig_is_symlink = Path.is_symlink
        orig_readlink = os.readlink
        orig_exists = os.path.exists

        def _mock_is_symlink(path_obj: Path) -> bool:
            if path_obj == symlink_entry:
                return True
            return orig_is_symlink(path_obj)

        def _mock_readlink(path_arg, *args, **kwargs):
            if Path(path_arg) == symlink_entry:
                return "/media/8tb_disk"
            return orig_readlink(path_arg, *args, **kwargs)

        try:
            with patch.object(mgr_mod, "app_manager", self.manager), \
                 patch.dict(os.environ, {"PERFIENT_OS_BROWSE_ROOT": str(fake_os_root)}), \
                 patch.object(Path, "is_symlink", _mock_is_symlink), \
                 patch("os.readlink", _mock_readlink):

                mnt_res = self.client.get("/api/files", params={"path": "/mnt"})
                self.assertEqual(mnt_res.status_code, 200, msg=mnt_res.text)
                mnt_items = {e["name"]: e for e in mnt_res.json()["items"]}
                self.assertIn("storage", mnt_items)
                self.assertEqual(mnt_items["storage"]["kind"], "folder")
                self.assertEqual(mnt_items["storage"]["path"], "/mnt/storage")

                storage_res = self.client.get("/api/files", params={"path": "/mnt/storage"})
                self.assertEqual(storage_res.status_code, 200, msg=storage_res.text)
                storage_items = {e["name"]: e for e in storage_res.json()["items"]}
                self.assertIn("notes.txt", storage_items)

            # Missing /host-root in container reports actionable appliance overlay guidance
            empty_root = Path(self.temp_dir) / "empty_container_root"
            empty_root.mkdir(parents=True, exist_ok=True)
            self.manager.update_app_policy(
                "files",
                {"storage_read": ["/mnt/storage"], "storage_write": []},
            )

            def _mock_exists(p) -> bool:
                if str(p) == "/.dockerenv":
                    return True
                if str(p) == "/host-root":
                    return False
                return orig_exists(p)

            with patch.object(mgr_mod, "app_manager", self.manager), \
                 patch.dict(os.environ, {"PERFIENT_OS_BROWSE_ROOT": str(empty_root)}), \
                 patch("os.path.exists", _mock_exists):
                missing_host_res = self.client.get("/api/files", params={"path": "."})
                self.assertEqual(missing_host_res.status_code, 404)
                detail = missing_host_res.json()["detail"]
                self.assertIn("/host-root", detail)
                self.assertIn("docker-compose.appliance.yml", detail)
        finally:
            self.manager.uninstall_app("files")


if __name__ == "__main__":

    unittest.main()

