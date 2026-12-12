"""
Tests for Extension AI-mode specs/CRUD, data/ storage paths, and moved GAIA/inference/workflows layout.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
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

import core.config as core_config  # noqa: E402
import server  # noqa: E402


class TestExtensionsAndDataLayout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(server.app)

    def test_extension_specs_endpoints_all_kinds(self):
        """AI-mode spec, doc, and template endpoints should return 200 for all supported kinds."""
        for kind in ("agent", "skill", "plugin", "workflow"):
            res = self.client.get(f"/api/extensions/specs/{kind}")
            self.assertEqual(res.status_code, 200, msg=f"spec failed for {kind}: {res.text}")
            data = res.json()
            for field in ("title", "description", "filename", "template_filename", "prompt", "template", "doc_content"):
                self.assertIn(field, data, msg=f"missing '{field}' for {kind}")
                self.assertTrue(str(data[field]).strip(), msg=f"empty '{field}' for {kind}")

            doc_res = self.client.get(f"/api/extensions/specs/{kind}/doc")
            self.assertEqual(doc_res.status_code, 200)
            doc_json = doc_res.json()
            self.assertIn("markdown", doc_json)
            self.assertTrue(len(doc_json["markdown"]) > 50)

            doc_dl = self.client.get(f"/api/extensions/specs/{kind}/doc?download=true")
            self.assertEqual(doc_dl.status_code, 200)
            self.assertIn("text/markdown", doc_dl.headers.get("content-type", ""))
            self.assertIn("attachment", doc_dl.headers.get("content-disposition", ""))

            tmpl_res = self.client.get(f"/api/extensions/specs/{kind}/template")
            self.assertEqual(tmpl_res.status_code, 200)
            self.assertEqual(tmpl_res.json().get("template"), data["template"])

            tmpl_dl = self.client.get(f"/api/extensions/specs/{kind}/template?download=true")
            self.assertEqual(tmpl_dl.status_code, 200)
            self.assertIn("text/yaml", tmpl_dl.headers.get("content-type", ""))

        missing = self.client.get("/api/extensions/specs/does-not-exist")
        self.assertEqual(missing.status_code, 404)

        wf_specs = self.client.get("/api/workflows/specs")
        self.assertEqual(wf_specs.status_code, 200)
        self.assertIn("template", wf_specs.json())

    def test_ai_mode_create_update_delete_stored_in_data_dirs(self):
        """AI-mode creation/update/delete for agent, skill, and plugin should persist under configured data dirs."""
        tmp_dir = Path(tempfile.mkdtemp(prefix="perfient_ext_test_"))
        orig_values = {
            "EXTENSION_DATA_DIR": server.EXTENSION_DATA_DIR,
            "AGENTS_DIR": server.AGENTS_DIR,
            "SKILLS_DIR": server.SKILLS_DIR,
            "PLUGIN_MANIFEST_DIR": server.PLUGIN_MANIFEST_DIR,
            "APP_MANIFEST_DIR": server.APP_MANIFEST_DIR,
            "SETTINGS_PATH": server.SETTINGS_PATH,
            "EXTENSION_SECRET_KEY_PATH": server.EXTENSION_SECRET_KEY_PATH,
        }
        try:
            agents_dir = tmp_dir / "agents"
            skills_dir = tmp_dir / "skills"
            plugins_dir = tmp_dir / "plugins"
            apps_dir = tmp_dir / "apps"
            for d in (agents_dir, skills_dir, plugins_dir, apps_dir):
                d.mkdir(parents=True, exist_ok=True)
            settings_path = tmp_dir / "settings.json"
            settings_path.write_text(json.dumps({}), encoding="utf-8")

            server.EXTENSION_DATA_DIR = tmp_dir
            server.AGENTS_DIR = agents_dir
            server.SKILLS_DIR = skills_dir
            server.PLUGIN_MANIFEST_DIR = plugins_dir
            server.APP_MANIFEST_DIR = apps_dir
            server.SETTINGS_PATH = str(settings_path)
            server.EXTENSION_SECRET_KEY_PATH = tmp_dir / "extension-secrets.key"
            server.AGENTS = server.load_agents()

            fake_addr = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
            with patch.object(server, "_require_app_hub_session", return_value="admin"), \
                 patch("socket.getaddrinfo", return_value=fake_addr):

                # 1. Agent via AI-mode starter template
                agent_spec = self.client.get("/api/extensions/specs/agent").json()
                res_agent = self.client.post("/api/extensions", json={"kind": "agent", "raw_yaml": agent_spec["template"]})
                self.assertEqual(res_agent.status_code, 200, msg=res_agent.text)
                self.assertEqual(res_agent.json().get("id"), "custom-assistant")
                self.assertTrue((agents_dir / "custom-assistant" / "agent.yaml").is_file())
                self.assertTrue((agents_dir / "custom-assistant" / "prompt.md").is_file())
                self.assertIn("custom-assistant", server.AGENTS)

                # Update agent via PUT with raw_yaml
                updated_agent_yaml = agent_spec["template"].replace("Custom Assistant", "Custom Assistant V2")
                upd_agent = self.client.put("/api/extensions/agent/custom-assistant", json={"kind": "agent", "raw_yaml": updated_agent_yaml})
                self.assertEqual(upd_agent.status_code, 200, msg=upd_agent.text)
                self.assertEqual(server.AGENTS["custom-assistant"]["name"], "Custom Assistant V2")

                # 2. Skill via AI-mode starter template (attached to 'general')
                skill_spec = self.client.get("/api/extensions/specs/skill").json()
                res_skill = self.client.post("/api/extensions", json={"kind": "skill", "raw_yaml": skill_spec["template"]})
                self.assertEqual(res_skill.status_code, 200, msg=res_skill.text)
                self.assertEqual(res_skill.json().get("id"), "quick-summarizer")
                skill_file = skills_dir / "quick-summarizer.md"
                self.assertTrue(skill_file.is_file())
                general_skills = {s["name"]: s for s in server.AGENTS["general"]["skills"]}
                self.assertIn("quick-summarizer", general_skills)

                # Create another skill targeting custom-assistant and test state toggle + PUT update
                custom_skill_yaml = (
                    "id: assistant-checklist\n"
                    "agent_id: custom-assistant\n"
                    "name: Assistant Checklist\n"
                    "description: Verifies structured task completion.\n"
                    "tools: []\n"
                    "triggers:\n"
                    "  - checklist\n"
                    "instructions: |\n"
                    "  Confirm every requirement is addressed.\n"
                )
                res_skill2 = self.client.post("/api/extensions", json={"kind": "skill", "raw_yaml": custom_skill_yaml})
                self.assertEqual(res_skill2.status_code, 200, msg=res_skill2.text)
                self.assertTrue((skills_dir / "assistant-checklist.md").is_file())
                custom_skills = {s["name"]: s for s in server.AGENTS["custom-assistant"]["skills"]}
                self.assertIn("assistant-checklist", custom_skills)

                toggle_res = self.client.patch(
                    "/api/extensions/skill/assistant-checklist/state",
                    json={"values": {"enabled": False, "agent_id": "custom-assistant"}},
                )
                self.assertEqual(toggle_res.status_code, 200, msg=toggle_res.text)
                updated_skill_yaml = custom_skill_yaml.replace("Assistant Checklist", "Assistant Checklist V2")
                upd_skill = self.client.put(
                    "/api/extensions/skill/assistant-checklist",
                    json={"kind": "skill", "raw_yaml": updated_skill_yaml},
                )
                self.assertEqual(upd_skill.status_code, 200, msg=upd_skill.text)
                reloaded_skills = {s["name"]: s for s in server.AGENTS["custom-assistant"]["skills"]}
                self.assertEqual(reloaded_skills["assistant-checklist"]["title"], "Assistant Checklist V2")

                # 3. Plugin via AI-mode starter template
                plugin_spec = self.client.get("/api/extensions/specs/plugin").json()
                res_plugin = self.client.post("/api/extensions", json={"kind": "plugin", "raw_yaml": plugin_spec["template"]})
                self.assertEqual(res_plugin.status_code, 200, msg=res_plugin.text)
                self.assertEqual(res_plugin.json().get("id"), "github-connector")
                plugin_file = plugins_dir / "github-connector.yaml"
                self.assertTrue(plugin_file.is_file())

                exts_res = self.client.get("/api/extensions")
                self.assertEqual(exts_res.status_code, 200)
                plugin_ids = {p["id"] for p in exts_res.json().get("plugins", [])}
                self.assertIn("github-connector", plugin_ids)

                updated_plugin_yaml = plugin_spec["template"].replace("GitHub Connector", "GitHub Connector V2")
                upd_plugin = self.client.put(
                    "/api/extensions/plugin/github-connector",
                    json={"kind": "plugin", "raw_yaml": updated_plugin_yaml},
                )
                self.assertEqual(upd_plugin.status_code, 200, msg=upd_plugin.text)
                self.assertEqual(server._yaml_manifest(plugin_file).get("name"), "GitHub Connector V2")

                # 4. Delete all created extensions and verify cleanup on disk
                del_plugin = self.client.delete("/api/extensions/plugin/github-connector")
                self.assertEqual(del_plugin.status_code, 200)
                self.assertFalse(plugin_file.exists())

                del_skill = self.client.delete("/api/extensions/skill/quick-summarizer?agent_id=general")
                self.assertEqual(del_skill.status_code, 200)
                self.assertFalse(skill_file.exists())

                del_skill2 = self.client.delete("/api/extensions/skill/assistant-checklist?agent_id=custom-assistant")
                self.assertEqual(del_skill2.status_code, 200)
                self.assertFalse((skills_dir / "assistant-checklist.md").exists())

                del_agent = self.client.delete("/api/extensions/agent/custom-assistant")
                self.assertEqual(del_agent.status_code, 200)
                self.assertFalse((agents_dir / "custom-assistant").exists())

                # 5. Workflow via AI-mode starter template (validated and cleaned up)
                import yaml as _yaml
                from workflows.models import WorkflowDefinition
                wf_spec = self.client.get("/api/extensions/specs/workflow").json()
                wf_parsed = _yaml.safe_load(wf_spec["template"])
                WorkflowDefinition.model_validate(wf_parsed)
                res_wf = self.client.post("/api/extensions", json={"kind": "workflow", "raw_yaml": wf_spec["template"]})
                self.assertEqual(res_wf.status_code, 200, msg=res_wf.text)
                del_wf = self.client.delete("/api/extensions/workflow/custom-workflow")
                self.assertEqual(del_wf.status_code, 200, msg=del_wf.text)
        finally:
            for attr, val in orig_values.items():
                setattr(server, attr, val)
            server.AGENTS = server.load_agents()
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_default_data_paths_and_repository_layout(self):
        """Verify config defaults point to data/ and moved GAIA, inference, and workflow packages work."""
        expected_data = (REPO_ROOT / "data").resolve()
        if not os.environ.get("PERFIENT_DATA_ROOT") and not os.environ.get("EXTENSION_DATA_DIR"):
            self.assertEqual(core_config.PERFIENT_DATA_ROOT.resolve(), expected_data)
            self.assertEqual(core_config.AGENTS_DIR.resolve(), expected_data / "agents")
            self.assertEqual(core_config.SKILLS_DIR.resolve(), expected_data / "skills")
            self.assertEqual(core_config.PLUGIN_MANIFEST_DIR.resolve(), expected_data / "plugins")
            self.assertEqual(core_config.APP_MANIFEST_DIR.resolve(), expected_data / "apps")
            self.assertEqual(core_config.INFERENCE_DIR.resolve(), expected_data / "inference")
            self.assertEqual(core_config.WORKFLOWS_DIR.resolve(), expected_data / "workflows")

        # GAIA and additional optional/native agents organized under data/agents
        self.assertTrue((expected_data / "agents" / "README.md").is_file())
        self.assertTrue((expected_data / "agents" / "gaia" / "Dockerfile").is_file())
        self.assertTrue((expected_data / "agents" / "gaia" / "docker-compose.yml").is_file())
        self.assertTrue((expected_data / "agents" / "gaia" / "agent.yaml").is_file())
        self.assertTrue((expected_data / "agents" / "gaia" / "gaia-entrypoint.sh").is_file())
        self.assertTrue((expected_data / "agents" / "gaia" / "gaia_server.py").is_file())
        self.assertTrue((expected_data / "agents" / "hermes" / "docker-compose.yml").is_file())
        self.assertTrue((expected_data / "agents" / "hermes" / "agent.yaml").is_file())
        self.assertTrue((expected_data / "agents" / "hermes" / "prompt.md").is_file())
        self.assertTrue((expected_data / "agents" / "openhands" / "docker-compose.yml").is_file())
        self.assertTrue((expected_data / "agents" / "openhands" / "agent.yaml").is_file())
        self.assertTrue((expected_data / "agents" / "research-analyst" / "agent.yaml").is_file())
        self.assertTrue((expected_data / "agents" / "devops-assistant" / "agent.yaml").is_file())
        self.assertFalse((expected_data / "agents" / "gaia.Dockerfile").exists())
        self.assertFalse((REPO_ROOT / "deployment" / "docker" / "gaia.Dockerfile").exists())
        self.assertFalse((REPO_ROOT / "deployment" / "gaia").exists())

        dockerfile_text = (expected_data / "agents" / "gaia" / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY gaia-entrypoint.sh", dockerfile_text)
        self.assertIn("COPY gaia_server.py", dockerfile_text)

        compose_text = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertNotIn("\n  gaia:", compose_text)
        self.assertNotIn("\n  lemonade:", compose_text)
        self.assertIn("./data:/opt/perfient/data:rw", compose_text)
        self.assertIn("AGENTS_DIR=/opt/perfient/data/agents", compose_text)
        self.assertIn("SKILLS_DIR=/opt/perfient/data/skills", compose_text)
        self.assertIn("PLUGINS_DIR=/opt/perfient/data/plugins", compose_text)

        # SearXNG plugin manifest and config in data/plugins
        self.assertTrue((expected_data / "plugins" / "searxng.yaml").is_file())
        self.assertTrue((expected_data / "plugins" / "searxng" / "settings.yml").is_file())
        self.assertFalse((REPO_ROOT / "deployment" / "searxng").exists())
        self.assertFalse((expected_data / "skills" / "searxng").exists())
        self.assertIn("./data/plugins/searxng/settings.yml:/etc/searxng/settings.yml:ro", compose_text)

        # Inference engines decoupled to data/inference (llama-cpp, lemonade, ollama, vllm)
        self.assertTrue((expected_data / "inference" / "README.md").is_file())
        for engine_id, module_name in (
            ("llama-cpp", "llama_cpp.py"),
            ("lemonade", "lemonade.py"),
            ("ollama", "ollama.py"),
            ("vllm", "vllm.py"),
        ):
            self.assertTrue((expected_data / "inference" / module_name).is_file())
            self.assertTrue((expected_data / "inference" / engine_id / "engine.yaml").is_file())
            self.assertTrue((expected_data / "inference" / engine_id / "docker-compose.yml").is_file())
        self.assertFalse((REPO_ROOT / "src" / "ai" / "providers" / "lemonade.py").exists())
        from inference import (
            LemonadeProvider,
            LlamaCppProvider,
            OllamaProvider,
            VLLMProvider,
            discover_inference_engines,
        )
        from ai.router import model_router
        self.assertIsNotNone(LemonadeProvider)
        self.assertIsNotNone(LlamaCppProvider)
        self.assertIsNotNone(OllamaProvider)
        self.assertIsNotNone(VLLMProvider)
        for prov_key in ("llama-cpp", "lemonade", "ollama", "vllm"):
            self.assertIsNotNone(model_router.get_provider(prov_key))
        discovered_ids = {e["id"] for e in discover_inference_engines(expected_data / "inference")}
        self.assertEqual(discovered_ids, {"lemonade", "llama-cpp", "ollama", "vllm"})

        # Workflows engine moved to data/workflows
        self.assertTrue((expected_data / "workflows" / "__init__.py").is_file())
        self.assertTrue((expected_data / "workflows" / "engine.py").is_file())
        self.assertTrue((expected_data / "workflows" / "models.py").is_file())
        self.assertFalse((REPO_ROOT / "src" / "core" / "workflows").exists())
        from workflows.engine import WorkflowEngine, workflow_engine
        self.assertIsNotNone(WorkflowEngine)
        self.assertGreaterEqual(len(workflow_engine.list_workflows()), 1)

    def test_searxng_plugin_visibility_interconnect_and_lifecycle(self):
        """Verify searxng.yaml visibility, interconnections, auth_method: none state, and service stop/start."""
        import types
        import yaml as _yaml
        from unittest.mock import MagicMock

        tmp_dir = Path(tempfile.mkdtemp(prefix="perfient_searxng_test_"))
        orig_values = {
            "EXTENSION_DATA_DIR": server.EXTENSION_DATA_DIR,
            "PLUGIN_MANIFEST_DIR": server.PLUGIN_MANIFEST_DIR,
            "APP_MANIFEST_DIR": server.APP_MANIFEST_DIR,
            "SETTINGS_PATH": server.SETTINGS_PATH,
            "EXTENSION_SECRET_KEY_PATH": server.EXTENSION_SECRET_KEY_PATH,
        }
        try:
            plugins_dir = tmp_dir / "plugins"
            apps_dir = tmp_dir / "apps"
            plugins_dir.mkdir(parents=True, exist_ok=True)
            apps_dir.mkdir(parents=True, exist_ok=True)

            # Copy checked-in searxng.yaml and settings.yml into isolated temp plugins dir
            real_searxng_manifest = REPO_ROOT / "data" / "plugins" / "searxng.yaml"
            real_searxng_settings = REPO_ROOT / "data" / "plugins" / "searxng" / "settings.yml"
            self.assertTrue(real_searxng_manifest.is_file())
            self.assertTrue(real_searxng_settings.is_file())
            shutil.copy2(real_searxng_manifest, plugins_dir / "searxng.yaml")
            (plugins_dir / "searxng").mkdir(parents=True, exist_ok=True)
            shutil.copy2(real_searxng_settings, plugins_dir / "searxng" / "settings.yml")

            # Also create a standalone auth_method: none plugin without a backing Docker service
            custom_none_manifest = {
                "id": "custom-public-api",
                "name": "Custom Public API",
                "description": "Public read-only docs endpoint",
                "auth_method": "none",
                "credentials": [],
                "capabilities": [
                    {
                        "action": "fetch_docs",
                        "description": "Fetch docs",
                        "endpoint": "https://api.github.com/zen",
                        "query_parameter": "q",
                    }
                ],
                "agent_ids": ["general"],
            }
            (plugins_dir / "custom-public-api.yaml").write_text(
                _yaml.safe_dump(custom_none_manifest, sort_keys=False),
                encoding="utf-8",
            )

            settings_path = tmp_dir / "settings.json"
            settings_path.write_text(json.dumps({"internet_access": True}), encoding="utf-8")

            server.EXTENSION_DATA_DIR = tmp_dir
            server.PLUGIN_MANIFEST_DIR = plugins_dir
            server.APP_MANIFEST_DIR = apps_dir
            server.SETTINGS_PATH = str(settings_path)
            # Ensure no Fernet key exists to prove auth_method: none does not need one
            server.EXTENSION_SECRET_KEY_PATH = tmp_dir / "nonexistent-extension-secrets.key"

            searxng_container = MagicMock()
            searxng_container.id = "searxng-container-id"
            searxng_container.status = "running"
            searxng_container.attrs = {"NetworkSettings": {"Networks": {server.GAIA_EGRESS_NETWORK: {}}}}

            def _stop(timeout=10):
                searxng_container.status = "exited"

            def _start():
                searxng_container.status = "running"

            searxng_container.stop.side_effect = _stop
            searxng_container.start.side_effect = _start

            fake_egress_net = MagicMock()

            class _FakeNotFound(Exception):
                pass

            def _get_container(name):
                if name == server.SEARXNG_CONTAINER_NAME:
                    return searxng_container
                raise _FakeNotFound(f"{name} not found")

            fake_client = MagicMock()
            fake_client.containers.get.side_effect = _get_container
            fake_client.networks.get.return_value = fake_egress_net

            fake_docker_errors = types.SimpleNamespace(NotFound=_FakeNotFound)
            fake_docker = types.SimpleNamespace(
                from_env=MagicMock(return_value=fake_client),
                errors=fake_docker_errors,
            )

            with patch.object(server, "_require_app_hub_session", return_value="admin"), \
                 patch.dict(os.environ, {"SEARXNG_SECRET": ""}, clear=False), \
                 patch.dict(sys.modules, {"docker": fake_docker, "docker.errors": fake_docker_errors}):

                # 1. Listed under /api/extensions with auth_method=none & builtin=True & connected=True
                exts = self.client.get("/api/extensions").json()
                plugins_by_id = {p["id"]: p for p in exts.get("plugins", [])}
                self.assertIn("searxng", plugins_by_id)
                self.assertEqual(plugins_by_id["searxng"].get("auth_method"), "none")
                self.assertTrue(plugins_by_id["searxng"].get("builtin"))
                self.assertTrue(plugins_by_id["searxng"].get("connected"))
                self.assertTrue(server._plugin_is_connected("searxng"))

                # Standalone auth_method: none plugin is connected by default without Fernet key
                self.assertIn("custom-public-api", plugins_by_id)
                self.assertTrue(plugins_by_id["custom-public-api"].get("connected"))
                self.assertTrue(server._plugin_is_connected("custom-public-api"))

                # 2. Listed in interconnections mesh and details endpoint
                mesh = self.client.get("/api/extensions/interconnections").json()
                entity_plugin_ids = {p["id"] for p in mesh["entities"]["plugins"]}
                self.assertIn("searxng", entity_plugin_ids)
                self.assertIn("searxng", mesh["connections"]["plugins"])

                details_res = self.client.get("/api/extensions/plugins/searxng/details")
                self.assertEqual(details_res.status_code, 200)
                details_json = details_res.json()
                self.assertEqual(details_json["plugin"]["id"], "searxng")
                self.assertTrue(details_json["service_config"]["secret_managed"])
                self.assertFalse(details_json["service_config"]["secret_configured"])

                # 2b. SearXNG secret view/save/regenerate endpoints persist to settings.yml without exposing raw secret on /details
                short_res = self.client.post(
                    "/api/extensions/plugins/searxng/secret",
                    json={"secret": "short"},
                )
                self.assertEqual(short_res.status_code, 400)

                custom_secret = "unit_test_searxng_secret_value_32ch"
                save_res = self.client.post(
                    "/api/extensions/plugins/searxng/secret",
                    json={"secret": custom_secret},
                )
                self.assertEqual(save_res.status_code, 200, msg=save_res.text)
                save_data = save_res.json()
                self.assertTrue(save_data["ok"])
                self.assertEqual(save_data["source"], "settings.yml")
                saved_yaml = _yaml.safe_load((plugins_dir / "searxng" / "settings.yml").read_text(encoding="utf-8"))
                self.assertEqual(saved_yaml["server"]["secret_key"], custom_secret)

                get_sec_res = self.client.get("/api/extensions/plugins/searxng/secret")
                self.assertEqual(get_sec_res.status_code, 200)
                self.assertEqual(get_sec_res.json()["secret"], custom_secret)

                details_after = self.client.get("/api/extensions/plugins/searxng/details").json()
                self.assertTrue(details_after["service_config"]["secret_configured"])
                self.assertEqual(details_after["service_config"]["secret_source"], "settings.yml")
                self.assertNotIn(custom_secret, json.dumps(details_after))
                self.assertEqual(details_after["service_config"]["secret_masked"], "unit****32ch")

                regen_res = self.client.post(
                    "/api/extensions/plugins/searxng/secret",
                    json={"regenerate": True},
                )
                self.assertEqual(regen_res.status_code, 200, msg=regen_res.text)
                regen_data = regen_res.json()
                self.assertNotEqual(regen_data["secret"], custom_secret)
                self.assertGreaterEqual(len(regen_data["secret"]), 32)

                # 3. Disconnect searxng stops container and updates state
                disc_res = self.client.delete("/api/extensions/plugins/searxng/connect")
                self.assertEqual(disc_res.status_code, 200, msg=disc_res.text)
                disc_data = disc_res.json()
                self.assertFalse(disc_data["connected"])
                self.assertTrue(disc_data["service_stopped"])
                searxng_container.stop.assert_called_once()
                self.assertEqual(searxng_container.status, "exited")
                self.assertFalse(server._plugin_is_connected("searxng"))

                # 4. _apply_internet_access keeps disconnected searxng stopped and detached
                searxng_container.status = "running"
                searxng_container.stop.reset_mock()
                fake_egress_net.connect.reset_mock()
                with patch.object(server, "_sync_searxng_app_networks") as mock_sync_apps:
                    server._apply_internet_access(server._load_box_settings())
                    searxng_container.stop.assert_called_once()
                    fake_egress_net.connect.assert_not_called()
                    mock_sync_apps.assert_called_once_with(fake_client, set())

                # 5. Reconnect searxng starts container and restores connected state
                conn_res = self.client.post("/api/extensions/plugins/searxng/connect", json={})
                self.assertEqual(conn_res.status_code, 200, msg=conn_res.text)
                conn_data = conn_res.json()
                self.assertTrue(conn_data["connected"])
                searxng_container.start.assert_called_once()
                self.assertEqual(searxng_container.status, "running")
                self.assertTrue(server._plugin_is_connected("searxng"))

                # 6. Built-in service plugin cannot be deleted
                del_res = self.client.delete("/api/extensions/plugin/searxng")
                self.assertEqual(del_res.status_code, 403)
                self.assertTrue((plugins_dir / "searxng.yaml").is_file())

                # 7. Standalone auth_method: none disconnect/reconnect without Fernet key
                d2 = self.client.delete("/api/extensions/plugins/custom-public-api/connect")
                self.assertEqual(d2.status_code, 200)
                self.assertFalse(server._plugin_is_connected("custom-public-api"))
                c2 = self.client.post("/api/extensions/plugins/custom-public-api/connect", json={})
                self.assertEqual(c2.status_code, 200)
                self.assertTrue(server._plugin_is_connected("custom-public-api"))
        finally:
            for attr, val in orig_values.items():
                setattr(server, attr, val)
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_github_readiness_scripts_docs_and_portable_compose(self):
        """Verify scripts cleanup, docs deduplication, secret sanitization, and cross-platform Compose."""
        import importlib.util
        import ipaddress
        import re
        import yaml as _yaml

        # 1. Scripts directory contains only the retained scripts + README.md
        scripts_dir = REPO_ROOT / "scripts"
        actual_files = {p.name for p in scripts_dir.iterdir() if p.is_file()}
        expected_scripts = {
            "README.md",
            "bootstrap-env.py",
            "repack_all_apps.py",
            "setup.py",
            "start-stack.sh",
            "sync_repo.py",
            "update_app_knowledge_base.py",
        }
        self.assertEqual(actual_files, expected_scripts)

        # 2. bootstrap-env.py generates SEARXNG_SECRET always and GAIA_API_KEY only when AGENT_RUNTIME=gaia
        spec = importlib.util.spec_from_file_location("bootstrap_env", scripts_dir / "bootstrap-env.py")
        bootstrap_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bootstrap_mod)
        tmp_env_root = Path(tempfile.mkdtemp(prefix="perfient_env_test_"))
        try:
            shutil.copy2(REPO_ROOT / ".env.example", tmp_env_root / ".env.example")
            env_path = bootstrap_mod.ensure_env(tmp_env_root)
            _, parsed = bootstrap_mod.parse_env(env_path.read_text(encoding="utf-8").splitlines())
            self.assertEqual(parsed.get("AGENT_RUNTIME"), "perfient")
            self.assertEqual(parsed.get("GAIA_API_KEY", ""), "")
            self.assertTrue(len(parsed.get("SEARXNG_SECRET", "")) >= 32)

            # Switching AGENT_RUNTIME=gaia causes ensure_env to populate a 64-char GAIA_API_KEY
            env_text = env_path.read_text(encoding="utf-8").replace("AGENT_RUNTIME=perfient", "AGENT_RUNTIME=gaia")
            env_path.write_text(env_text, encoding="utf-8")
            bootstrap_mod.ensure_env(tmp_env_root)
            _, parsed_gaia = bootstrap_mod.parse_env(env_path.read_text(encoding="utf-8").splitlines())
            self.assertEqual(len(parsed_gaia.get("GAIA_API_KEY", "")), 64)
        finally:
            shutil.rmtree(tmp_env_root, ignore_errors=True)

        # 3. Redundant docs, openwrt_config, and unused Dockerfiles are removed
        self.assertFalse((REPO_ROOT / "openwrt_config").exists())
        self.assertFalse((REPO_ROOT / "src" / "routers" / "docs").exists())
        self.assertFalse((REPO_ROOT / "deployment" / "docker" / "code-runner.Dockerfile").exists())
        self.assertFalse((REPO_ROOT / "deployment" / "docker" / "app-installer.Dockerfile").exists())
        docs_files = {p.name for p in (REPO_ROOT / "docs").iterdir() if p.is_file()}
        self.assertEqual(
            docs_files,
            {"CREATE_APP_KNOWLEDGE_BASE.md", "PERFIENT_PLATFORM_API.md", "WORKFLOW_SPEC.md"},
        )

        # 4. Sanitized tunnel template, nginx config, backend routers, and frontend (no hardcoded secrets/IPs/box hostnames)
        frpc_text = (REPO_ROOT / "deployment" / "tunnel" / "frpc.toml").read_text(encoding="utf-8")
        for tpl_var in (
            "{{ .Envs.FRP_SERVER_ADDR }}",
            "{{ .Envs.FRP_SERVER_PORT }}",
            "{{ .Envs.FRP_AUTH_TOKEN }}",
            "{{ .Envs.FRP_SUBDOMAIN }}",
            "{{ .Envs.FRP_SSH_REMOTE_PORT }}",
        ):
            self.assertIn(tpl_var, frpc_text)

        # Every Go text/template expression anywhere in frpc.toml (including comments) must be valid
        import tomllib
        template_exprs = re.findall(r"\{\{.*?\}\}", frpc_text, flags=re.DOTALL)
        self.assertGreaterEqual(len(template_exprs), 5)
        for expr in template_exprs:
            self.assertRegex(expr, r"^\{\{\s*\.Envs\.[A-Z][A-Z0-9_]*\s*\}\}$")
        self.assertFalse(any("{{" in ln or "}}" in ln for ln in frpc_text.splitlines() if ln.lstrip().startswith("#")))
        rendered_frpc = (
            frpc_text
            .replace("{{ .Envs.FRP_SERVER_ADDR }}", "tunnel.example.com")
            .replace("{{ .Envs.FRP_SERVER_PORT }}", "7000")
            .replace("{{ .Envs.FRP_AUTH_TOKEN }}", "test-token")
            .replace("{{ .Envs.FRP_SUBDOMAIN }}", "alpha")
            .replace("{{ .Envs.FRP_SSH_REMOTE_PORT }}", "6000")
        )
        parsed_frpc = tomllib.loads(rendered_frpc)
        self.assertEqual(parsed_frpc["proxies"][0]["subdomain"], "alpha")

        nginx_text = (REPO_ROOT / "deployment" / "nginx" / "nginx.conf").read_text(encoding="utf-8")
        self.assertIn("server_name _;", nginx_text)

        ipv4_re = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
        no_public_ip_files = [
            REPO_ROOT / "deployment" / "tunnel" / "frpc.toml",
            REPO_ROOT / "deployment" / "nginx" / "nginx.conf",
            REPO_ROOT / "src" / "routers" / "backup.py",
            REPO_ROOT / "frontend" / "index.html",
            REPO_ROOT / "frontend" / "js" / "settings.js",
        ]
        for file_path in no_public_ip_files:
            content = file_path.read_text(encoding="utf-8")
            self.assertNotIn("alpha.box", content, msg=f"Hardcoded remote box domain found in {file_path}")
            self.assertNotIn("SOVEREIGN_CORE_SECRET", content, msg=f"Hardcoded token found in {file_path}")
            for match in ipv4_re.findall(content):
                if match.startswith("255."):
                    continue
                try:
                    addr = ipaddress.IPv4Address(match)
                except ValueError:
                    continue
                self.assertFalse(
                    addr.is_global,
                    msg=f"Unexpected global IP literal {match} found in {file_path}",
                )
        device_text = (REPO_ROOT / "src" / "routers" / "device.py").read_text(encoding="utf-8")
        self.assertNotIn("alpha.box", device_text)

        # 5. Portable docker-compose.yml parses cleanly and avoids Linux-only hard mounts
        compose_text = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        compose_data = _yaml.safe_load(compose_text)
        self.assertIn("services", compose_data)
        self.assertIn("perfient-storage", compose_data.get("volumes", {}))
        for linux_only in ("/mnt/storage/8tb_archive", "/dev/kfd", "/etc/shadow", "/run/NetworkManager"):
            self.assertNotIn(linux_only, compose_text)

        # 6. Appliance overlay docker-compose.appliance.yml & Lemonade AMD GPU overlay
        appliance_text = (REPO_ROOT / "docker-compose.appliance.yml").read_text(encoding="utf-8")
        appliance_data = _yaml.safe_load(appliance_text)
        self.assertIn("services", appliance_data)
        self.assertIn("perfient-network-gate", appliance_data["services"])
        for hw_token in ("/mnt/storage/8tb_archive", "/etc/shadow", "ENABLE_APPLIANCE_WATCHDOGS=${ENABLE_APPLIANCE_WATCHDOGS:-1}"):
            self.assertIn(hw_token, appliance_text)
        amd_gpu_text = (REPO_ROOT / "data" / "inference" / "lemonade" / "docker-compose.amd-gpu.yml").read_text(encoding="utf-8")
        self.assertIn("/dev/kfd", amd_gpu_text)
        amd_gpu_data = _yaml.safe_load(amd_gpu_text)
        self.assertTrue(amd_gpu_data.get("services", {}).get("lemonade", {}).get("image"))
        gaia_dockerfile = (REPO_ROOT / "data" / "agents" / "gaia" / "Dockerfile").read_text(encoding="utf-8")
        self.assertNotIn("gaia_agent_chat", gaia_dockerfile)
        self.assertIn("libatomic1", gaia_dockerfile)

    def test_setup_script_defaults_and_interactive_modes(self):
        """scripts/setup.py should request SEARXNG_SECRET only in Step 1 and agent credentials conditionally in Step 3."""
        import importlib.util

        setup_path = REPO_ROOT / "scripts" / "setup.py"
        spec = importlib.util.spec_from_file_location("perfient_setup", setup_path)
        setup_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(setup_mod)

        tmp_dir = Path(tempfile.mkdtemp(prefix="perfient_setup_test_"))
        try:
            env_file = tmp_dir / ".env"

            # 1. Non-interactive defaults generate SEARXNG_SECRET, default AGENT_RUNTIME=perfient / INFERENCE_ENGINE=llama-cpp, and leave GAIA_API_KEY empty
            values_first = setup_mod.run_setup(
                env_file,
                non_interactive=True,
                print_fn=lambda *a, **kw: None,
                availability_fn=lambda _h: True,
            )
            self.assertGreaterEqual(len(values_first["SEARXNG_SECRET"]), 32)
            self.assertEqual(values_first["AGENT_RUNTIME"], "perfient")
            self.assertEqual(values_first["INFERENCE_ENGINE"], "llama-cpp")
            self.assertEqual(values_first["GAIA_API_KEY"], "")
            self.assertEqual(values_first["HERMES_API_KEY"], "")
            parsed = setup_mod.parse_env_file(env_file)
            for key in setup_mod.KNOWN_KEYS:
                self.assertIn(key, parsed)
            self.assertEqual(parsed["FRP_SERVER_PORT"], "7000")
            self.assertEqual(parsed["COOKIE_SECURE"], "1")
            self.assertEqual(parsed["PERFIENT_LOCAL_DOMAIN"], "http://perfientbox.local")
            self.assertEqual(parsed["ENABLE_APPLIANCE_WATCHDOGS"], "1")
            self.assertEqual(parsed["AGENT_RUNTIME"], "perfient")
            self.assertEqual(parsed["INFERENCE_ENGINE"], "llama-cpp")
            self.assertEqual(parsed["EMBEDDING_MODEL_NAME"], "nomic-embed-text-v1.5-GGUF")
            self.assertEqual(parsed["IMAGE_MODEL"], "FLUX.1-schnell")
            self.assertNotIn("LEMONADE_IMAGE_MODEL", parsed)
            self.assertNotIn("INFERENCE_BASE_URL", parsed)
            self.assertNotIn("CODE_STORAGE_HOST_PATH", parsed)
            self.assertNotIn("SEARXNG_VERSION", parsed)

            # 1b. Auto-increment local domain when perfientbox.local / perfientbox2.local are already taken
            taken_hosts = {"perfientbox.local", "perfientbox2.local"}
            second_box_env = tmp_dir / ".env.box3"
            box3_vals = setup_mod.run_setup(
                second_box_env,
                non_interactive=True,
                print_fn=lambda *a, **kw: None,
                availability_fn=lambda h: h not in taken_hosts,
            )
            self.assertEqual(box3_vals["PERFIENT_LOCAL_DOMAIN"], "http://perfientbox3.local")
            self.assertEqual(
                setup_mod._suggest_available_local_domain(availability_fn=lambda h: h != "perfientbox.local"),
                "http://perfientbox2.local",
            )

            # 2. Re-running with --defaults preserves SEARXNG_SECRET unless force_regenerate_secrets=True
            values_second = setup_mod.run_setup(
                env_file,
                non_interactive=True,
                print_fn=lambda *a, **kw: None,
            )
            self.assertEqual(values_second["SEARXNG_SECRET"], values_first["SEARXNG_SECRET"])

            # 2b. Legacy LEMONADE_IMAGE_MODEL, AGENT_RUNTIME=native, INFERENCE_ENGINE=none migrate cleanly
            legacy_env = tmp_dir / ".env.legacy"
            legacy_env.write_text(
                "LEMONADE_IMAGE_MODEL=custom-flux-dev\nAGENT_RUNTIME=native\nINFERENCE_ENGINE=none\n",
                encoding="utf-8",
            )
            migrated = setup_mod.run_setup(
                legacy_env,
                non_interactive=True,
                print_fn=lambda *a, **kw: None,
            )
            self.assertEqual(migrated["IMAGE_MODEL"], "custom-flux-dev")
            self.assertEqual(migrated["AGENT_RUNTIME"], "perfient")
            self.assertEqual(migrated["INFERENCE_ENGINE"], "llama-cpp")
            migrated_parsed = setup_mod.parse_env_file(legacy_env)
            self.assertEqual(migrated_parsed["IMAGE_MODEL"], "custom-flux-dev")
            self.assertEqual(migrated_parsed["AGENT_RUNTIME"], "perfient")
            self.assertEqual(migrated_parsed["INFERENCE_ENGINE"], "llama-cpp")
            self.assertNotIn("LEMONADE_IMAGE_MODEL", migrated_parsed)

            # 2c. core.config.resolve_image_endpoints resolves engine-agnostic endpoints
            from unittest import mock as _mock
            from core import config as core_config

            with _mock.patch.dict(os.environ, {}, clear=True):
                self.assertEqual(
                    core_config.resolve_image_endpoints(),
                    (
                        "http://lemonade:13305/v1/images/generations",
                        "http://lemonade:13305/v1/images/edits",
                    ),
                )
            with _mock.patch.dict(os.environ, {"INFERENCE_ENGINE": "llama-cpp"}, clear=True):
                self.assertEqual(
                    core_config.resolve_image_endpoints(),
                    (
                        "http://llama-cpp:8080/v1/images/generations",
                        "http://llama-cpp:8080/v1/images/edits",
                    ),
                )
            with _mock.patch.dict(os.environ, {"INFERENCE_BASE_URL": "http://gpu.local:9000/v1"}, clear=True):
                self.assertEqual(
                    core_config.resolve_image_endpoints(),
                    (
                        "http://gpu.local:9000/v1/images/generations",
                        "http://gpu.local:9000/v1/images/edits",
                    ),
                )
            with _mock.patch.dict(
                os.environ,
                {"IMAGE_API_URL": "http://sd.local:7860/v1/images/generations"},
                clear=True,
            ):
                self.assertEqual(
                    core_config.resolve_image_endpoints(),
                    (
                        "http://sd.local:7860/v1/images/generations",
                        "http://sd.local:7860/v1/images/edits",
                    ),
                )
            with _mock.patch.dict(
                os.environ,
                {"LEMONADE_IMAGE_URL": "http://legacy-lemonade:13305/v1/images/generations"},
                clear=True,
            ):
                self.assertEqual(
                    core_config.resolve_image_endpoints(),
                    (
                        "http://legacy-lemonade:13305/v1/images/generations",
                        "http://legacy-lemonade:13305/v1/images/edits",
                    ),
                )

            values_regen = setup_mod.run_setup(
                env_file,
                non_interactive=True,
                force_regenerate_secrets=True,
                print_fn=lambda *a, **kw: None,
            )
            self.assertNotEqual(values_regen["SEARXNG_SECRET"], values_first["SEARXNG_SECRET"])

            # 3. Interactive mode with AGENT_RUNTIME=hermes:
            #    Step 1 validates/checks local domain availability (custom taken -> switches to suggested perfientbox2.local)
            #    Step 2 skips single-option models (EMBEDDING_MODEL_NAME, IMAGE_MODEL)
            #    Step 3 prompts PERFIENT_PUBLIC_BASE_URL & FRP without PERFIENT_CUSTOM_APP_DOMAIN
            #    Step 4 is removed (ENABLE_APPLIANCE_WATCHDOGS=1 always enabled)
            custom_env = tmp_dir / ".env.interactive"
            custom_env.write_text("CUSTOM_TEAM_FLAG=enabled\n", encoding="utf-8")
            seen_prompts_hermes: list[str] = []
            seen_output_hermes: list[str] = []
            answers_hermes = iter([
                "http://takenbox.local",    # Step 1: taken host typed by user
                "n",                        # decline using taken host -> switches default to suggested
                "",                         # accept suggested http://perfientbox2.local
                "hermes",                   # Step 2: AGENT_RUNTIME
                "",                         # accept auto-generated HERMES_API_KEY
                "llama-cpp",                # INFERENCE_ENGINE
                "Llama-3.3-70B",            # CHAT_MODEL_NAME (EMBEDDING & IMAGE skipped as single-option)
                "y",                        # Step 3: configure remote access & FRP tunnel?
                "https://mybox.example.com",# PERFIENT_PUBLIC_BASE_URL (in Step 3)
                "frp.example.com",          # FRP_SERVER_ADDR
                "not-a-port",               # invalid FRP_SERVER_PORT (triggers retry)
                "7443",                     # valid FRP_SERVER_PORT
                "frp-secret-token-xyz",     # FRP_AUTH_TOKEN
                "mybox",                    # FRP_SUBDOMAIN
                "6022",                     # FRP_SSH_REMOTE_PORT
            ])

            def _capture_hermes(prompt: str) -> str:
                seen_prompts_hermes.append(prompt)
                return next(answers_hermes)

            collected = setup_mod.run_setup(
                custom_env,
                non_interactive=False,
                appliance=True,
                input_fn=_capture_hermes,
                print_fn=lambda *a, **kw: seen_output_hermes.append(" ".join(str(x) for x in a)),
                availability_fn=lambda h: h not in {"perfientbox.local", "takenbox.local"},
            )
            joined_prompts = "\n".join(seen_prompts_hermes)
            for forbidden in (
                "SEARXNG_SECRET",
                "COOKIE_SECURE",
                "GAIA_API_KEY",
                "INFERENCE_BASE_URL",
                "CODE_STORAGE_HOST_PATH",
                "SEARXNG_VERSION",
                "PERFIENT_CUSTOM_APP_DOMAIN",
                "EMBEDDING_MODEL_NAME",
                "IMAGE_MODEL",
                "ENABLE_APPLIANCE_WATCHDOGS",
                "PERFIENT_CLOUD_ROUTER_URL",
                "PERFIENT_CLOUD_ROUTER_API_KEY",
            ):
                self.assertNotIn(forbidden, joined_prompts)
            agent_prompt = next(p for p in seen_prompts_hermes if "AGENT_RUNTIME" in p)
            self.assertNotIn("custom", agent_prompt)
            self.assertNotIn("native", agent_prompt)
            self.assertNotIn("ollama", agent_prompt)
            engine_prompt = next(p for p in seen_prompts_hermes if "INFERENCE_ENGINE" in p)
            self.assertNotIn("none", engine_prompt)
            self.assertNotIn("auto", engine_prompt)
            self.assertIn("Qwen2.5-VL-7B-Instruct-GGUF", joined_prompts)
            self.assertIn("Qwen2.5-Coder-7B-Instruct-GGUF", joined_prompts)
            self.assertIn("Gemma-4-E4B-it-GGUF", joined_prompts)
            self.assertIn("App Hub", joined_prompts)
            self.assertTrue(any("App Hub" in line for line in seen_output_hermes))
            self.assertTrue(any("Confirmed: http://perfientbox2.local is available" in line for line in seen_output_hermes))

            saved = setup_mod.parse_env_file(custom_env)
            self.assertEqual(saved["COOKIE_SECURE"], "1")
            self.assertEqual(saved["PERFIENT_LOCAL_DOMAIN"], "http://perfientbox2.local")
            self.assertEqual(saved["PERFIENT_PUBLIC_BASE_URL"], "https://mybox.example.com")
            self.assertEqual(saved["PERFIENT_CUSTOM_APP_DOMAIN"], "example.com")
            self.assertEqual(saved["AGENT_RUNTIME"], "hermes")
            self.assertEqual(len(saved["HERMES_API_KEY"]), 64)
            self.assertEqual(saved["GAIA_API_KEY"], "")
            self.assertEqual(saved["INFERENCE_ENGINE"], "llama-cpp")
            self.assertEqual(saved["CHAT_MODEL_NAME"], "Llama-3.3-70B")
            self.assertEqual(saved["EMBEDDING_MODEL_NAME"], "nomic-embed-text-v1.5-GGUF")
            self.assertEqual(saved["IMAGE_MODEL"], "FLUX.1-schnell")
            self.assertNotIn("PERFIENT_CLOUD_ROUTER_URL", saved)
            self.assertNotIn("PERFIENT_CLOUD_ROUTER_API_KEY", saved)
            self.assertEqual(saved["FRP_SERVER_ADDR"], "frp.example.com")
            self.assertEqual(saved["FRP_SERVER_PORT"], "7443")
            self.assertEqual(saved["FRP_AUTH_TOKEN"], "frp-secret-token-xyz")
            self.assertEqual(saved["FRP_SUBDOMAIN"], "mybox")
            self.assertEqual(saved["FRP_SSH_REMOTE_PORT"], "6022")
            self.assertEqual(saved["ENABLE_APPLIANCE_WATCHDOGS"], "1")
            self.assertEqual(saved["CUSTOM_TEAM_FLAG"], "enabled")
            self.assertEqual(
                setup_mod.compose_command_for(collected, appliance=True),
                "docker compose -f docker-compose.yml -f docker-compose.appliance.yml -f data/inference/llama-cpp/docker-compose.yml -f data/agents/hermes/docker-compose.yml --profile tunnel up -d --build",
            )
            self.assertEqual(
                setup_mod.compose_command_for(collected, appliance=False),
                "docker compose -f docker-compose.yml -f data/inference/llama-cpp/docker-compose.yml -f data/agents/hermes/docker-compose.yml --profile tunnel up -d --build",
            )

            # 4. Interactive mode with AGENT_RUNTIME=gaia prompts for GAIA_API_KEY only inside Step 2 and skips Step 3
            gaia_env = tmp_dir / ".env.gaia"
            seen_prompts_gaia: list[str] = []
            seen_output_gaia: list[str] = []
            answers_gaia = iter([
                "",             # Step 1: accept auto-suggested http://perfientbox.local
                "gaia",         # Step 2: AGENT_RUNTIME
                "",             # accept auto-generated GAIA_API_KEY
                "lemonade",     # INFERENCE_ENGINE
                "",             # accept default CHAT_MODEL_NAME (single-option EMBEDDING/IMAGE skipped)
                "n",            # Step 3: skip remote access & FRP tunnel
            ])

            def _capture_gaia(prompt: str) -> str:
                seen_prompts_gaia.append(prompt)
                return next(answers_gaia)

            collected_gaia = setup_mod.run_setup(
                gaia_env,
                non_interactive=False,
                input_fn=_capture_gaia,
                print_fn=lambda *a, **kw: seen_output_gaia.append(" ".join(str(x) for x in a)),
                availability_fn=lambda _h: True,
            )
            gaia_idx = [i for i, p in enumerate(seen_prompts_gaia) if "GAIA_API_KEY" in p]
            agent_idx = [i for i, p in enumerate(seen_prompts_gaia) if "AGENT_RUNTIME" in p]
            self.assertEqual(len(gaia_idx), 1)
            self.assertGreater(gaia_idx[0], agent_idx[0])
            self.assertNotIn("PERFIENT_PUBLIC_BASE_URL", "\n".join(seen_prompts_gaia))
            self.assertTrue(any("Settings -> Device -> Device Access" in line for line in seen_output_gaia))
            self.assertEqual(len(collected_gaia["GAIA_API_KEY"]), 64)
            self.assertEqual(
                setup_mod.compose_command_for(collected_gaia),
                "docker compose -f docker-compose.yml -f data/inference/lemonade/docker-compose.yml -f data/agents/gaia/docker-compose.yml up -d --build",
            )

            # 5. compose_command_for emits each overlay once (no duplicate lemonade overlay) and rejects removed options
            appliance_lemonade_cmd = setup_mod.compose_command_for(
                {
                    "ENABLE_APPLIANCE_WATCHDOGS": "1",
                    "INFERENCE_ENGINE": "lemonade",
                    "AGENT_RUNTIME": "gaia",
                    "FRP_SERVER_ADDR": "frp.example.com",
                },
                appliance=True,
            )
            self.assertEqual(
                appliance_lemonade_cmd,
                "docker compose -f docker-compose.yml -f docker-compose.appliance.yml -f data/inference/lemonade/docker-compose.yml -f data/agents/gaia/docker-compose.yml --profile tunnel up -d --build",
            )
            self.assertEqual(appliance_lemonade_cmd.count("data/inference/lemonade/docker-compose.yml"), 1)
            self.assertNotIn("docker-compose.amd-gpu.yml", appliance_lemonade_cmd)

            self.assertFalse(setup_mod._validate_agent_runtime("custom")[0])
            self.assertFalse(setup_mod._validate_agent_runtime("native")[0])
            self.assertEqual(setup_mod._validate_agent_runtime("perfient"), (True, "perfient"))
            self.assertFalse(setup_mod._validate_inference_engine("none")[0])
            self.assertFalse(setup_mod._validate_inference_engine("auto")[0])
            self.assertEqual(setup_mod._validate_inference_engine("llama-cpp"), (True, "llama-cpp"))

            # 6. Single-label PERFIENT_CUSTOM_APP_DOMAIN migrates into FRP_SUBDOMAIN + base domain
            migrated_env = tmp_dir / ".env.migrated"
            migrated_env.write_text(
                "PERFIENT_CUSTOM_APP_DOMAIN=alpha\nPERFIENT_PUBLIC_BASE_URL=https://box.perfient.com\n",
                encoding="utf-8",
            )
            migrated_vals = setup_mod.run_setup(
                migrated_env,
                non_interactive=True,
                print_fn=lambda *a, **kw: None,
                availability_fn=lambda _h: True,
            )
            self.assertEqual(migrated_vals["FRP_SUBDOMAIN"], "alpha")
            self.assertEqual(migrated_vals["PERFIENT_CUSTOM_APP_DOMAIN"], "box.perfient.com")
            self.assertEqual(migrated_vals["PERFIENT_PUBLIC_BASE_URL"], "https://alpha.box.perfient.com")

            # Pre-fill FRP_SUBDOMAIN from PERFIENT_PUBLIC_BASE_URL in Step 3 when empty
            prefill_env = tmp_dir / ".env.prefill"
            prefill_answers = iter([
                "",                                 # Step 1: local domain default
                "", "", "",                         # Step 2: agent, engine, chat model
                "y", "https://alpha.box.perfient.com",
                "frp.example.com", "7000", "frp-secret-token", "", "6000",
            ])
            prefilled = setup_mod.run_setup(
                prefill_env,
                non_interactive=False,
                input_fn=lambda _prompt: next(prefill_answers),
                print_fn=lambda *a, **kw: None,
                availability_fn=lambda _h: True,
            )
            self.assertEqual(prefilled["FRP_SUBDOMAIN"], "alpha")
            self.assertEqual(prefilled["PERFIENT_CUSTOM_APP_DOMAIN"], "box.perfient.com")

            # 7. GPU-aware inference recommendation & automatic AMD GPU compose file selection
            self.assertEqual(setup_mod._recommended_inference_engine("amd")[0], "lemonade")
            self.assertEqual(setup_mod._recommended_inference_engine("nvidia")[0], "vllm")
            self.assertEqual(setup_mod._recommended_inference_engine("apple")[0], "llama-cpp")
            self.assertEqual(setup_mod._recommended_inference_engine("cpu")[0], "llama-cpp")

            amd_cmd = setup_mod.compose_command_for(
                {"INFERENCE_ENGINE": "lemonade", "AGENT_RUNTIME": "gaia"},
                gpu_type="amd",
            )
            self.assertEqual(
                amd_cmd,
                "docker compose -f docker-compose.yml -f data/inference/lemonade/docker-compose.amd-gpu.yml -f data/agents/gaia/docker-compose.yml up -d --build",
            )

            # When an agent also provides docker-compose.amd-gpu.yml, it is automatically chosen for AMD GPU
            mock_root = tmp_dir / "mock_repo"
            (mock_root / "data" / "inference" / "lemonade").mkdir(parents=True)
            (mock_root / "data" / "inference" / "lemonade" / "docker-compose.amd-gpu.yml").write_text("services: {}\n", encoding="utf-8")
            (mock_root / "data" / "agents" / "gaia").mkdir(parents=True)
            (mock_root / "data" / "agents" / "gaia" / "docker-compose.amd-gpu.yml").write_text("services: {}\n", encoding="utf-8")
            self.assertEqual(
                setup_mod.compose_command_for(
                    {"INFERENCE_ENGINE": "lemonade", "AGENT_RUNTIME": "gaia"},
                    gpu_type="amd",
                    root=mock_root,
                ),
                "docker compose -f docker-compose.yml -f data/inference/lemonade/docker-compose.amd-gpu.yml -f data/agents/gaia/docker-compose.amd-gpu.yml up -d --build",
            )

            amd_env = tmp_dir / ".env.amd"
            amd_outputs: list[str] = []
            amd_prompts: list[str] = []
            amd_answers = iter([
                "",             # Step 1: local domain default
                "gaia", "",     # Step 2: agent + auto GAIA_API_KEY
                "",             # accept GPU-recommended INFERENCE_ENGINE (lemonade)
                "",             # accept CHAT_MODEL_NAME
                "n",            # Step 3: skip remote access
            ])
            amd_vals = setup_mod.run_setup(
                amd_env,
                non_interactive=False,
                input_fn=lambda p: (amd_prompts.append(p), next(amd_answers))[1],
                print_fn=lambda *a, **kw: amd_outputs.append(" ".join(str(x) for x in a)),
                availability_fn=lambda _h: True,
                gpu_type="amd",
            )
            self.assertEqual(amd_vals["INFERENCE_ENGINE"], "lemonade")
            self.assertTrue(any("lemonade" in line and "AMD" in line for line in amd_outputs))
            self.assertTrue(any("data/inference/lemonade/docker-compose.amd-gpu.yml" in line for line in amd_outputs))
            self.assertTrue(any("recommended: lemonade" in p for p in amd_prompts))
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_setup_script_preflight_checks(self):
        """scripts/setup.py should verify host resources and Docker CLI/Compose/Daemon before writing .env."""
        import importlib.util

        setup_path = REPO_ROOT / "scripts" / "setup.py"
        spec = importlib.util.spec_from_file_location("perfient_setup_preflight", setup_path)
        setup_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(setup_mod)

        def _healthy_runner(cmd, timeout=10):
            if cmd[:3] == ["docker", "compose", "version"]:
                return True, "Docker Compose version v2.29.7"
            if cmd[:2] == ["docker", "info"]:
                return True, "Server Version: 27.3.1"
            return False, ""

        # 1. Healthy host & Docker passes with no warnings
        lines_ok: list[str] = []
        with patch.object(setup_mod, "_detect_cpu_cores", return_value=8), \
             patch.object(setup_mod, "_detect_total_ram_gb", return_value=32.0), \
             patch.object(setup_mod, "_detect_disk_free_gb", return_value=120.0), \
             patch.object(setup_mod, "_detect_gpu_hint", return_value="None detected (CPU mode)"):
            res_ok = setup_mod.run_preflight_checks(
                print_fn=lambda *a, **kw: lines_ok.append(" ".join(str(x) for x in a)),
                command_runner=_healthy_runner,
                which_fn=lambda name: "/usr/bin/docker" if name == "docker" else None,
            )
        self.assertTrue(res_ok["ok"])
        self.assertEqual(res_ok["errors"], [])
        self.assertEqual(res_ok["warnings"], [])
        self.assertTrue(res_ok["docker_cli"])
        self.assertTrue(res_ok["docker_compose"])
        self.assertTrue(res_ok["docker_daemon"])
        self.assertEqual(res_ok["gpu_type"], "cpu")
        self.assertTrue(any("Docker Daemon: Active and responsive" in ln for ln in lines_ok))

        # 2. Low CPU/RAM/disk emits 3 warnings but still passes when Docker is healthy
        with patch.object(setup_mod, "_detect_cpu_cores", return_value=2), \
             patch.object(setup_mod, "_detect_total_ram_gb", return_value=4.0), \
             patch.object(setup_mod, "_detect_disk_free_gb", return_value=10.0), \
             patch.object(setup_mod, "_detect_gpu_hint", return_value="None detected (CPU mode)"):
            res_warn = setup_mod.run_preflight_checks(
                print_fn=lambda *a, **kw: None,
                command_runner=_healthy_runner,
                which_fn=lambda name: "/usr/bin/docker" if name == "docker" else None,
            )
        self.assertTrue(res_warn["ok"])
        self.assertEqual(res_warn["errors"], [])
        self.assertEqual(len(res_warn["warnings"]), 3)

        # 3. Missing Docker CLI fails cleanly
        with patch.object(setup_mod, "_detect_cpu_cores", return_value=8), \
             patch.object(setup_mod, "_detect_total_ram_gb", return_value=32.0), \
             patch.object(setup_mod, "_detect_disk_free_gb", return_value=120.0), \
             patch.object(setup_mod, "_detect_gpu_hint", return_value="None detected (CPU mode)"):
            res_no_cli = setup_mod.run_preflight_checks(
                print_fn=lambda *a, **kw: None,
                command_runner=_healthy_runner,
                which_fn=lambda _name: None,
            )
        self.assertFalse(res_no_cli["ok"])
        self.assertFalse(res_no_cli["docker_cli"])
        self.assertFalse(res_no_cli["docker_compose"])
        self.assertFalse(res_no_cli["docker_daemon"])
        self.assertTrue(any("Docker is not installed" in err for err in res_no_cli["errors"]))

        # 4. Docker CLI present, Docker Compose v2 missing fails cleanly
        with patch.object(setup_mod, "_detect_cpu_cores", return_value=8), \
             patch.object(setup_mod, "_detect_total_ram_gb", return_value=32.0), \
             patch.object(setup_mod, "_detect_disk_free_gb", return_value=120.0), \
             patch.object(setup_mod, "_detect_gpu_hint", return_value="None detected (CPU mode)"):
            res_no_compose = setup_mod.run_preflight_checks(
                print_fn=lambda *a, **kw: None,
                command_runner=lambda cmd, timeout=10: (cmd[:2] == ["docker", "info"], ""),
                which_fn=lambda name: "/usr/bin/docker" if name == "docker" else None,
            )
        self.assertFalse(res_no_compose["ok"])
        self.assertTrue(res_no_compose["docker_cli"])
        self.assertFalse(res_no_compose["docker_compose"])

        # 5. Docker CLI + Compose present, Docker daemon stopped fails cleanly
        with patch.object(setup_mod, "_detect_cpu_cores", return_value=8), \
             patch.object(setup_mod, "_detect_total_ram_gb", return_value=32.0), \
             patch.object(setup_mod, "_detect_disk_free_gb", return_value=120.0), \
             patch.object(setup_mod, "_detect_gpu_hint", return_value="None detected (CPU mode)"):
            res_no_daemon = setup_mod.run_preflight_checks(
                print_fn=lambda *a, **kw: None,
                command_runner=lambda cmd, timeout=10: (cmd[:3] == ["docker", "compose", "version"], "v2.29.7"),
                which_fn=lambda name: "/usr/bin/docker" if name == "docker" else None,
            )
        self.assertFalse(res_no_daemon["ok"])
        self.assertTrue(res_no_daemon["docker_cli"])
        self.assertTrue(res_no_daemon["docker_compose"])
        self.assertFalse(res_no_daemon["docker_daemon"])
        self.assertTrue(any("Docker daemon is not running" in err for err in res_no_daemon["errors"]))

        # 5b. Linux root-owned Docker socket: docker info permission denied, systemctl active -> passes with sudo/group warning
        def _perm_denied_active_runner(cmd, timeout=10):
            if cmd[:3] == ["docker", "compose", "version"]:
                return True, "Docker Compose version 2.40.3"
            if cmd[:2] == ["docker", "info"]:
                return False, "Client: Docker Engine\npermission denied while trying to connect to the Docker daemon socket at unix:///var/run/docker.sock"
            if cmd[:3] == ["sudo", "-n", "docker"]:
                return False, "sudo: a password is required"
            if cmd[:3] == ["systemctl", "is-active", "docker"]:
                return True, "active"
            return False, ""

        with patch.object(setup_mod, "_detect_cpu_cores", return_value=16), \
             patch.object(setup_mod, "_detect_total_ram_gb", return_value=32.0), \
             patch.object(setup_mod, "_detect_disk_free_gb", return_value=500.0), \
             patch.object(setup_mod, "_detect_gpu_hint", return_value="AMD ROCm/Vulkan GPU (/dev/kfd, /dev/dri)"):
            res_perm_active = setup_mod.run_preflight_checks(
                print_fn=lambda *a, **kw: None,
                command_runner=_perm_denied_active_runner,
                which_fn=lambda name: f"/usr/bin/{name}" if name in {"docker", "sudo", "systemctl"} else None,
            )
        self.assertTrue(res_perm_active["ok"])
        self.assertTrue(res_perm_active["docker_daemon"])
        self.assertTrue(res_perm_active["docker_requires_sudo"])
        self.assertEqual(res_perm_active["gpu_type"], "amd")
        self.assertEqual(res_perm_active["errors"], [])
        self.assertEqual(len(res_perm_active["warnings"]), 1)
        self.assertIn("sudo", res_perm_active["warnings"][0])
        self.assertIn("docker group", res_perm_active["warnings"][0])

        # 5c. Permission denied and systemctl reports inactive -> fails cleanly
        def _perm_denied_inactive_runner(cmd, timeout=10):
            if cmd[:3] == ["docker", "compose", "version"]:
                return True, "Docker Compose version 2.40.3"
            if cmd[:2] == ["docker", "info"]:
                return False, "Client: Docker Engine\npermission denied while trying to connect to the Docker daemon socket"
            if cmd[:3] == ["sudo", "-n", "docker"]:
                return False, "sudo: a password is required"
            if cmd[:3] == ["systemctl", "is-active", "docker"]:
                return False, "inactive"
            return False, ""

        with patch.object(setup_mod, "_detect_cpu_cores", return_value=16), \
             patch.object(setup_mod, "_detect_total_ram_gb", return_value=32.0), \
             patch.object(setup_mod, "_detect_disk_free_gb", return_value=500.0), \
             patch.object(setup_mod, "_detect_gpu_hint", return_value="None detected (CPU mode)"):
            res_perm_inactive = setup_mod.run_preflight_checks(
                print_fn=lambda *a, **kw: None,
                command_runner=_perm_denied_inactive_runner,
                which_fn=lambda name: f"/usr/bin/{name}" if name in {"docker", "sudo", "systemctl"} else None,
            )
        self.assertFalse(res_perm_inactive["ok"])
        self.assertFalse(res_perm_inactive["docker_daemon"])
        self.assertFalse(res_perm_inactive["docker_requires_sudo"])

        # 5d. _run_probe combines stdout and stderr so stderr permission errors aren't masked by stdout headers
        probe_ok, probe_out = setup_mod._run_probe(
            [sys.executable, "-c", "import sys; print('stdout-hdr'); print('permission denied', file=sys.stderr); sys.exit(1)"]
        )
        self.assertFalse(probe_ok)
        self.assertIn("stdout-hdr", probe_out)
        self.assertIn("permission denied", probe_out)

        # 6. CLI flags --precheck-only, default fail gate, and --skip-precheck
        with patch.object(setup_mod, "run_preflight_checks", return_value={"ok": True, "errors": [], "warnings": []}):
            self.assertEqual(setup_mod.main(["--precheck-only"]), 0)
        with patch.object(setup_mod, "run_preflight_checks", return_value={"ok": False, "errors": ["err"], "warnings": []}):
            self.assertEqual(setup_mod.main(["--precheck-only"]), 1)

        tmp_dir = Path(tempfile.mkdtemp(prefix="perfient_precheck_cli_"))
        try:
            target_env = tmp_dir / ".env"
            with patch.object(setup_mod, "run_preflight_checks", return_value={"ok": False, "errors": ["err"], "warnings": []}):
                self.assertEqual(setup_mod.main(["--defaults", "--env-file", str(target_env)]), 1)
                self.assertFalse(target_env.exists())

            with patch.object(setup_mod, "run_preflight_checks", side_effect=AssertionError("should be skipped")):
                self.assertEqual(
                    setup_mod.main(["--defaults", "--skip-precheck", "--env-file", str(target_env)]),
                    0,
                )
            self.assertTrue(target_env.is_file())
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_backup_and_device_tunnel_env_configuration(self):
        """Backup tunnel and device tunnel endpoints should resolve exclusively from env vars cleanly."""
        import routers.backup as backup_router

        frpc_path = str(REPO_ROOT / "deployment" / "tunnel" / "frpc.toml")

        with patch.dict(
            os.environ,
            {
                "FRPC_CONFIG_PATH": frpc_path,
                "FRP_SERVER_ADDR": "",
                "FRP_SERVER_PORT": "",
                "FRP_AUTH_TOKEN": "",
                "FRP_SUBDOMAIN": "",
                "PERFIENT_PUBLIC_BASE_URL": "",
                "PERFIENT_LOCAL_DOMAIN": "",
            },
        ):
            unconfigured = backup_router._get_tunnel_server_config()
            self.assertFalse(unconfigured["configured"])
            self.assertEqual(unconfigured["server_addr"], "")
            self.assertEqual(unconfigured["auth_token"], "")
            self.assertEqual(unconfigured["endpoint"], "")

            with patch.object(server, "_require_app_hub_session", return_value="admin"), \
                 patch.object(server, "_load_box_settings", return_value={"device_access": True}), \
                 patch.object(server, "_get_device_access_tunnel_status", return_value={"tunnel_active": False, "status": "stopped"}):
                res_unconf = self.client.get("/api/device/tunnel")
                self.assertEqual(res_unconf.status_code, 200)
                body_unconf = res_unconf.json()
                self.assertEqual(body_unconf["remote_domain"], "")
                self.assertEqual(body_unconf["local_domain"], "http://localhost")

        with patch.dict(
            os.environ,
            {
                "FRPC_CONFIG_PATH": frpc_path,
                "FRP_SERVER_ADDR": "tunnel.example.com",
                "FRP_SERVER_PORT": "7443",
                "FRP_AUTH_TOKEN": "test-token-123",
                "PERFIENT_PUBLIC_BASE_URL": "https://mybox.example.com",
                "PERFIENT_LOCAL_DOMAIN": "http://localhost:8080",
            },
        ):
            configured = backup_router._get_tunnel_server_config()
            self.assertTrue(configured["configured"])
            self.assertEqual(configured["server_addr"], "tunnel.example.com")
            self.assertEqual(configured["server_port"], 7443)
            self.assertEqual(configured["auth_token"], "test-token-123")
            self.assertEqual(configured["endpoint"], "tunnel.example.com:7443")

            with patch.object(server, "_require_app_hub_session", return_value="admin"), \
                 patch.object(server, "_load_box_settings", return_value={"device_access": True}), \
                 patch.object(server, "_get_device_access_tunnel_status", return_value={"tunnel_active": True, "status": "running"}):
                res_conf = self.client.get("/api/device/tunnel")
                self.assertEqual(res_conf.status_code, 200)
                body_conf = res_conf.json()
                self.assertEqual(body_conf["remote_domain"], "https://mybox.example.com")
                self.assertEqual(body_conf["local_domain"], "http://localhost:8080")

        import core.config as core_config

        # Single-label PERFIENT_CUSTOM_APP_DOMAIN normalization & bare public URL upgrade
        domain_cases = [
            (
                {"PERFIENT_PUBLIC_BASE_URL": "https://box.perfient.com", "PERFIENT_CUSTOM_APP_DOMAIN": "alpha", "FRP_SUBDOMAIN": ""},
                "https://alpha.box.perfient.com",
                "box.perfient.com",
                "alpha",
            ),
            (
                {"PERFIENT_PUBLIC_BASE_URL": "", "PERFIENT_CUSTOM_APP_DOMAIN": "alpha", "FRP_SUBDOMAIN": ""},
                "https://alpha.box.perfient.com",
                "box.perfient.com",
                "alpha",
            ),
            (
                {"PERFIENT_PUBLIC_BASE_URL": "https://alpha.box.perfient.com", "PERFIENT_CUSTOM_APP_DOMAIN": "alpha", "FRP_SUBDOMAIN": ""},
                "https://alpha.box.perfient.com",
                "box.perfient.com",
                "alpha",
            ),
            (
                {"PERFIENT_PUBLIC_BASE_URL": "", "PERFIENT_CUSTOM_APP_DOMAIN": "alpha.box.perfient.com", "FRP_SUBDOMAIN": "alpha"},
                "https://alpha.box.perfient.com",
                "box.perfient.com",
                "alpha",
            ),
            (
                {"PERFIENT_PUBLIC_BASE_URL": "", "PERFIENT_CUSTOM_APP_DOMAIN": "box.perfient.com", "FRP_SUBDOMAIN": "alpha"},
                "https://alpha.box.perfient.com",
                "box.perfient.com",
                "alpha",
            ),
        ]
        for env_overrides, expected_remote, expected_app_domain, expected_sub in domain_cases:
            with patch.dict(os.environ, env_overrides):
                resolved = core_config.resolve_remote_access_config()
                self.assertEqual(resolved["remote_domain"], expected_remote)
                self.assertEqual(resolved["custom_app_domain"], expected_app_domain)
                self.assertEqual(resolved["subdomain"], expected_sub)
                with patch.object(server, "_require_app_hub_session", return_value="admin"), \
                     patch.object(server, "_load_box_settings", return_value={"device_access": True}), \
                     patch.object(server, "_get_device_access_tunnel_status", return_value={"tunnel_active": True, "status": "running"}):
                    res = self.client.get("/api/device/tunnel")
                    self.assertEqual(res.status_code, 200)
                    self.assertEqual(res.json()["remote_domain"], expected_remote)

        # Nginx auth_request /_custom_app_auth must receive 403 (not 404) for unknown hosts to avoid 500s
        with patch.object(server, "PERFIENT_CUSTOM_APP_DOMAIN", "box.perfient.com"):
            res_resolve = self.client.get("/api/extensions/apps/resolve-host?host=alpha.box.perfient.com")
            self.assertEqual(res_resolve.status_code, 403)
            res_consume = self.client.get("/api/extensions/apps/consume-launch?host=alpha.box.perfient.com&ticket=invalid")
            self.assertEqual(res_consume.status_code, 404)

    def test_device_access_remote_server_configuration(self):
        """Settings -> Device -> Device Access should support Own Server setup or Perfient Server contact notice."""
        saved_states: list[dict] = []
        box_settings: dict = {"device_access": False}

        def _fake_load():
            return dict(box_settings)

        def _fake_save(new_settings):
            box_settings.clear()
            box_settings.update(new_settings)
            saved_states.append(dict(new_settings))

        with patch.dict(
            os.environ,
            {
                "FRP_SERVER_ADDR": "",
                "FRP_SERVER_PORT": "",
                "FRP_AUTH_TOKEN": "",
                "FRP_SUBDOMAIN": "",
                "FRP_SSH_REMOTE_PORT": "",
                "PERFIENT_PUBLIC_BASE_URL": "",
                "PERFIENT_LOCAL_DOMAIN": "http://perfientbox.local",
            },
        ), patch.object(server, "_require_app_hub_session", return_value="admin"), \
             patch.object(server, "_load_box_settings", side_effect=_fake_load), \
             patch.object(server, "_save_box_settings", side_effect=_fake_save), \
             patch.object(server, "_get_device_access_tunnel_status", return_value={"tunnel_active": False, "status": "stopped"}), \
             patch.object(server, "_apply_device_access_tunnel", return_value={"tunnel_active": True, "status": "running"}):

            # 1. Initially unconfigured
            init_res = self.client.get("/api/device/tunnel")
            self.assertEqual(init_res.status_code, 200)
            init_data = init_res.json()
            self.assertFalse(init_data["remote_configured"])
            self.assertEqual(init_data["remote_provider"], "")
            self.assertEqual(init_data["local_domain"], "http://perfientbox.local")

            # 2. Selecting Perfient Server asks user to contact the Perfient team
            perf_res = self.client.post("/api/device/tunnel/configure", json={"provider": "perfient"})
            self.assertEqual(perf_res.status_code, 200, msg=perf_res.text)
            perf_data = perf_res.json()
            self.assertTrue(perf_data["ok"])
            self.assertEqual(perf_data["provider"], "perfient")
            self.assertTrue(perf_data["contact_required"])
            self.assertFalse(perf_data["remote_configured"])
            self.assertIn("Perfient team", perf_data["message"])

            # 3. Own Server validation failure when missing FRP server address
            bad_res = self.client.post(
                "/api/device/tunnel/configure",
                json={"provider": "own", "frp_server_addr": "", "frp_auth_token": "tok"},
            )
            self.assertEqual(bad_res.status_code, 400)

            # 4. Configuring Own Server stores config, updates domains, and enables tunnel
            own_res = self.client.post(
                "/api/device/tunnel/configure",
                json={
                    "provider": "own",
                    "public_base_url": "https://mybox.example.com",
                    "frp_server_addr": "frp.example.com",
                    "frp_server_port": 7443,
                    "frp_auth_token": "secret-frp-token-xyz",
                    "frp_subdomain": "mybox",
                    "frp_ssh_remote_port": 6022,
                },
            )
            self.assertEqual(own_res.status_code, 200, msg=own_res.text)
            own_data = own_res.json()
            self.assertTrue(own_data["ok"])
            self.assertEqual(own_data["provider"], "own")
            self.assertTrue(own_data["remote_configured"])
            self.assertFalse(own_data["contact_required"])
            self.assertTrue(own_data["tunnel_active"])
            self.assertEqual(own_data["remote_domain"], "https://mybox.example.com")
            self.assertEqual(own_data["remote_config"]["frp_server_addr"], "frp.example.com")
            self.assertEqual(own_data["remote_config"]["frp_server_port"], 7443)
            self.assertTrue(own_data["remote_config"]["frp_auth_token_configured"])
            self.assertNotIn("secret-frp-token-xyz", json.dumps(own_data))
            self.assertTrue(saved_states)

    def test_licensing_compliance_qr_and_decoupled_catalog(self):
        """Verify BSL 1.1 license, notices, Apache-2.0 defaults, clean-room QR SVG, removed refs, and inference catalog."""
        import yaml as _yaml
        from routers import qr_engine

        # 1. BSL 1.1 License & Notices
        license_text = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("Business Source License 1.1", license_text)
        self.assertIn("Perfient Technologies", license_text)
        self.assertIn("99", license_text)
        self.assertIn("Apache License, Version 2.0", license_text)

        notice_text = (REPO_ROOT / "NOTICE").read_text(encoding="utf-8")
        self.assertIn("Business Source License 1.1", notice_text)
        self.assertIn("THIRD_PARTY_NOTICES.md", notice_text)

        notices_md = (REPO_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        self.assertIn("AGPL-3.0", notices_md)
        self.assertIn("https://github.com/searxng/searxng", notices_md)
        self.assertIn("FLUX.1-schnell", notices_md)
        self.assertIn("nomic-embed-text-v1.5-GGUF", notices_md)

        # 2. SearXNG unmodified AGPL metadata
        searxng_meta = _yaml.safe_load((REPO_ROOT / "data" / "plugins" / "searxng.yaml").read_text(encoding="utf-8"))
        self.assertEqual(searxng_meta.get("license"), "AGPL-3.0-or-later")
        self.assertTrue(searxng_meta.get("unmodified_upstream"))
        self.assertEqual(searxng_meta.get("source_url"), "https://github.com/searxng/searxng")

        # 3. No third-party qrcodejs in frontend; clean-room ISO 18004 SVG generator passes structural invariants
        self.assertFalse((REPO_ROOT / "frontend" / "js" / "qrcode.min.js").exists())
        settings_js = (REPO_ROOT / "frontend" / "js" / "settings.js").read_text(encoding="utf-8")
        self.assertNotIn("var QRCode", settings_js)

        for sample, min_size in (
            ("hello", 21),
            ("otpauth://totp/Perfient%20Box:admin?secret=JBSWY3DPEHPK3PXP&issuer=Perfient%20Box", 25),
            ("https://perfient.com/" + ("a" * 160), 45),
        ):
            matrix = qr_engine.generate_qr_matrix(sample)
            size = len(matrix)
            self.assertGreaterEqual(size, min_size)
            self.assertTrue(all(len(row) == size for row in matrix))
            # Check 7x7 finder outer border (all dark) at all 3 corners + fixed dark module
            for corner_r, corner_c in ((0, 0), (0, size - 7), (size - 7, 0)):
                for d in range(7):
                    self.assertTrue(matrix[corner_r][corner_c + d])
                    self.assertTrue(matrix[corner_r + 6][corner_c + d])
                    self.assertTrue(matrix[corner_r + d][corner_c])
                    self.assertTrue(matrix[corner_r + d][corner_c + 6])
            self.assertTrue(matrix[size - 8][8])
            # Check alternating timing pattern on row 6
            for c in range(8, size - 8):
                self.assertEqual(matrix[6][c], c % 2 == 0)
            svg = qr_engine.generate_qr_svg(sample, size=180)
            self.assertTrue(svg.startswith("<svg "))
            self.assertTrue(svg.endswith("</svg>"))

        # 4. Zero removed third-party references across source/frontend/data/docs/compose
        banned_tokens = (
            "n" + "8n",
            "site" + "chat",
            "sd-" + "turbo",
            "embedding" + "gemma",
        )
        scan_roots = [
            REPO_ROOT / "src",
            REPO_ROOT / "frontend",
            REPO_ROOT / "data",
            REPO_ROOT / "scripts",
            REPO_ROOT / "deployment",
            REPO_ROOT / "docs",
        ]
        scan_files = [
            REPO_ROOT / ".env.example",
            REPO_ROOT / "docker-compose.yml",
            REPO_ROOT / "docker-compose.appliance.yml",
            REPO_ROOT / "README.md",
            REPO_ROOT / "CONTRIBUTING.md",
            REPO_ROOT / "tests" / "test_customer_support.py",
        ]
        for root_dir in scan_roots:
            for p in root_dir.rglob("*"):
                if p.is_file() and "__pycache__" not in p.parts and p.suffix.lower() not in {".png", ".jpg", ".jpeg", ".zip", ".pyc", ".sqlite3"}:
                    scan_files.append(p)
        for p in scan_files:
            lower = p.read_text(encoding="utf-8", errors="ignore").lower()
            for tok in banned_tokens:
                self.assertNotIn(tok, lower, msg=f"Removed reference '{tok}' found in {p}")

        # 5. Inference engine catalog & Apache-2.0 model endpoints
        engines_res = self.client.get("/api/inference/engines")
        self.assertEqual(engines_res.status_code, 200)
        engine_ids = {e["id"] for e in engines_res.json().get("engines", [])}
        self.assertEqual(engine_ids, {"llama-cpp", "lemonade", "ollama", "vllm"})

        models_res = self.client.get("/api/ai/models")
        self.assertEqual(models_res.status_code, 200)
        model_ids = {m["id"] for m in models_res.json().get("local_models", [])}
        self.assertIn("FLUX.1-schnell", model_ids)
        self.assertIn("nomic-embed-text-v1.5-GGUF", model_ids)

        runtime_res = self.client.get("/api/system/runtime")
        self.assertEqual(runtime_res.status_code, 200)
        runtime_json = runtime_res.json()
        self.assertIn("configured_agent_runtime", runtime_json)
        rt_ids = {r["id"] for r in runtime_json.get("runtimes", [])}
        self.assertIn("llama-cpp-server", rt_ids)
        self.assertIn("gaia-runtime", rt_ids)
        self.assertIn("hermes-runtime", rt_ids)

    def test_runtime_matches_compose_containers_via_docker_sdk(self):
        from unittest import mock
        import routers.system as sys_router

        compose_entries = [
            {
                "name": "core_os_backend",
                "status": "running",
                "health": "",
                "compose_project": "perfientos",
                "compose_service": "perfient-core-os",
                "image": "perfientos-core:local",
            },
            {
                "name": "perfient_web_gateway",
                "status": "running",
                "health": "healthy",
                "compose_project": "perfientos",
                "compose_service": "perfient-web-gateway",
                "image": "perfientos-gw:local",
            },
            {
                "name": "system_portal",
                "status": "running",
                "health": "",
                "compose_project": "perfientos",
                "compose_service": "perfient-portal",
                "image": "nginx:alpine",
            },
            {
                "name": "perfient_searxng",
                "status": "running",
                "health": "",
                "compose_project": "perfientos",
                "compose_service": "perfient-searxng",
                "image": "ghcr.io/searxng/searxng:latest",
            },
            {
                "name": "hermes",
                "status": "running",
                "health": "",
                "compose_project": "perfientos",
                "compose_service": "hermes",
                "image": "nousresearch/hermes-agent:latest",
            },
            {
                "name": "llama_cpp_server",
                "status": "running",
                "health": "unhealthy",
                "compose_project": "perfientos",
                "compose_service": "llama-cpp",
                "image": "ghcr.io/ggml-org/llama.cpp:server",
            },
            {
                "name": "perfient_tunnel_client",
                "status": "running",
                "health": "",
                "compose_project": "perfientos",
                "compose_service": "perfient-tunnel-client",
                "image": "snowdreamtech/frpc:latest",
            },
            {
                "name": "perfient_portal_desktop",
                "status": "running",
                "health": "",
                "compose_project": "perfient-desktop",
                "compose_service": "perfient-portal",
                "image": "nginx:alpine",
            },
        ]
        snap = {
            "available": True,
            "project": "perfientos",
            "by_name": {e["name"]: e for e in compose_entries},
            "by_project_service": {
                e["compose_service"]: e
                for e in compose_entries
                if e["compose_project"] == "perfientos"
            },
            "project_containers": [e for e in compose_entries if e["compose_project"] == "perfientos"],
            "has_code_runner_image": True,
        }

        class _FakeResp:
            def __init__(self, status_code: int, text: str = "ok"):
                self.status_code = status_code
                self.text = text
                self.ok = 200 <= status_code < 400

        def _fake_get(url: str, timeout: float = 1.0):
            if "llama-cpp:8080/health" in url:
                return _FakeResp(503, '{"error":{"message":"Loading model","type":"unavailable_error","code":503}}')
            if any(
                h in url
                for h in (
                    "perfient-web-gateway:8090/health",
                    "perfient-portal:80",
                    "perfient-searxng:8080",
                    "hermes:8642/health",
                )
            ):
                return _FakeResp(200, "ok")
            raise sys_router.requests.ConnectionError(f"Unreachable: {url}")

        class _FakeContainer:
            def logs(self, tail=50, stdout=True, stderr=True):
                return b"hermes line 1\nhermes line 2\n"

        class _FakeClient:
            class _Containers:
                @staticmethod
                def get(name):
                    if name != "hermes":
                        raise RuntimeError("not found")
                    return _FakeContainer()

            containers = _Containers()

            @staticmethod
            def close():
                return None

        with mock.patch.object(sys_router, "_snapshot_docker_containers", return_value=snap), mock.patch.object(
            sys_router.requests, "get", side_effect=_fake_get
        ), mock.patch.object(sys_router, "_get_docker_client", return_value=_FakeClient()):
            res = self.client.get("/api/system/runtime")
            self.assertEqual(res.status_code, 200)
            payload = res.json()
            runtimes = payload["runtimes"]
            by_id = {r["id"]: r for r in runtimes}

            for expected_online in (
                "perfient-core-os",
                "perfient-web-gateway",
                "perfient-portal",
                "searxng-gateway",
                "hermes-runtime",
                "perfient-tunnel-client",
            ):
                self.assertIn(expected_online, by_id)
                self.assertTrue(by_id[expected_online]["installed"])
                self.assertEqual(by_id[expected_online]["status"], "online")

            self.assertEqual(by_id["llama-cpp-server"]["installed"], True)
            self.assertEqual(by_id["llama-cpp-server"]["status"], "starting")
            self.assertEqual(by_id["llama-cpp-server"].get("status_detail"), "Loading model")
            self.assertEqual(by_id["code-runner"]["status"], "standby")
            self.assertNotIn("perfient_portal_desktop", {r.get("container") for r in runtimes})

            # Installed/active services sort ahead of not_installed optional runtimes
            ids_in_order = [r["id"] for r in runtimes]
            self.assertLess(ids_in_order.index("hermes-runtime"), ids_in_order.index("ollama-server"))
            self.assertLess(ids_in_order.index("llama-cpp-server"), ids_in_order.index("vllm-server"))

            llama_status = self.client.get("/api/system/runtime/llama-cpp-server/status").json()
            self.assertEqual(llama_status["status"], "starting")
            self.assertEqual(llama_status.get("status_detail"), "Loading model")

            hermes_status = self.client.get("/api/system/runtime/hermes-runtime/status").json()
            self.assertEqual(hermes_status["status"], "online")
            self.assertTrue(hermes_status["healthy"])

            logs_res = self.client.get("/api/system/runtime/hermes-runtime/logs").json()
            self.assertEqual(logs_res["source"], "docker")
            self.assertEqual(logs_res["logs"], ["hermes line 1", "hermes line 2"])

    def test_agents_and_runtime_categorization_and_single_service_switching(self):
        """Verify agent/inference categorization and single-active Docker service enforcement."""
        from unittest import mock
        import core.runtime_manager as runtime_manager
        import routers.system as sys_router

        class _FakeDockerVolume:
            def __init__(self, name: str):
                self.name = name

        class _FakeDockerNetwork:
            def __init__(self, name: str):
                self.name = name
                self.connected: list[tuple[str, list[str] | None]] = []

            def connect(self, container, aliases=None):
                self.connected.append((container.name, list(aliases) if aliases else None))

        class _FakeDockerContainer:
            def __init__(self, name: str, status: str, service: str, image: str, env_list=None, networks=None, mounts=None):
                self.name = name
                self.id = f"cid-{name}"
                self.status = status
                self.stop_calls = 0
                self.start_calls = 0
                self.remove_calls = 0
                self.create_kwargs: dict = {}
                self.attrs = {
                    "Config": {
                        "Image": image,
                        "Env": list(env_list or []),
                        "Labels": {
                            "com.docker.compose.project": "perfientos",
                            "com.docker.compose.service": service,
                        },
                    },
                    "State": {"Status": status, "Health": {}},
                    "NetworkSettings": {"Networks": dict(networks or {"perfientos_default": {}, "perfient-gaia-backend": {}})},
                    "Mounts": list(mounts or []),
                }

            def reload(self):
                self.attrs["State"]["Status"] = self.status

            def stop(self, timeout=15):
                self.stop_calls += 1
                self.status = "exited"
                self.reload()

            def start(self):
                self.start_calls += 1
                self.status = "running"
                self.reload()

            def remove(self):
                self.remove_calls += 1

        containers_map: dict[str, _FakeDockerContainer] = {
            "core_os_backend": _FakeDockerContainer(
                "core_os_backend",
                "running",
                "perfient-core-os",
                "perfientos-core:local",
                networks={"perfientos_default": {}, "perfient-gaia-backend": {}, "perfient-apps": {}},
                mounts=[{"Type": "bind", "Source": "/mnt/storage/8tb_archive", "Destination": "/data"}],
            ),
            "gaia": _FakeDockerContainer(
                "gaia",
                "running",
                "gaia",
                "perfientos-gaia:local",
                env_list=["LEMONADE_BASE_URL=http://lemonade:13305/api/v1"],
            ),
            "lemonade": _FakeDockerContainer(
                "lemonade",
                "running",
                "lemonade",
                "ghcr.io/lemonade-sdk/lemonade-server:latest",
            ),
        }
        networks_map = {
            "perfientos_default": _FakeDockerNetwork("perfientos_default"),
            "perfient-gaia-backend": _FakeDockerNetwork("perfient-gaia-backend"),
        }

        class _ContainersAPI:
            @staticmethod
            def get(name):
                if name not in containers_map:
                    raise RuntimeError(f"NotFound: {name}")
                return containers_map[name]

            @staticmethod
            def list(all=True):
                return list(containers_map.values())

            @staticmethod
            def create(image, **kwargs):
                cname = kwargs["name"]
                env_dict = kwargs.get("environment") or {}
                env_list = [f"{k}={v}" for k, v in env_dict.items()]
                svc = (kwargs.get("labels") or {}).get("com.docker.compose.service", cname)
                c = _FakeDockerContainer(cname, "created", svc, image, env_list=env_list)
                c.create_kwargs = dict(kwargs)
                containers_map[cname] = c
                return c

        class _ImagesAPI:
            @staticmethod
            def get(name):
                return {"id": name}

        class _NetworksAPI:
            @staticmethod
            def get(name):
                if name not in networks_map:
                    raise RuntimeError(f"Network not found: {name}")
                return networks_map[name]

            @staticmethod
            def create(name, driver="bridge"):
                networks_map[name] = _FakeDockerNetwork(name)
                return networks_map[name]

        class _VolumesAPI:
            @staticmethod
            def list():
                return [_FakeDockerVolume("perfientos_hermes-data"), _FakeDockerVolume("perfientos_ollama-data")]

        class _FakeDockerClient:
            containers = _ContainersAPI()
            images = _ImagesAPI()
            networks = _NetworksAPI()
            volumes = _VolumesAPI()

            @staticmethod
            def close():
                return None

        def _live_snap(snap=None):
            if snap is not None:
                return snap
            entries = []
            for c in containers_map.values():
                labels = c.attrs["Config"]["Labels"]
                entries.append({
                    "name": c.name,
                    "status": c.status,
                    "health": "",
                    "compose_project": labels.get("com.docker.compose.project", ""),
                    "compose_service": labels.get("com.docker.compose.service", ""),
                    "image": c.attrs["Config"]["Image"],
                })
            return {
                "available": True,
                "project": "perfientos",
                "by_name": {e["name"]: e for e in entries},
                "by_project_service": {e["compose_service"]: e for e in entries},
                "project_containers": entries,
                "has_code_runner_image": False,
            }

        class _FakeResp:
            def __init__(self, status_code: int, text: str = "ok"):
                self.status_code = status_code
                self.text = text
                self.ok = 200 <= status_code < 400

        def _fake_health_get(url: str, timeout: float = 1.0):
            if any(h in url for h in ("gaia:8080/health", "lemonade:13305/live", "hermes:8642/health", "ollama:11434/api/tags")):
                return _FakeResp(200, "ok")
            raise sys_router.requests.ConnectionError(f"Unreachable: {url}")

        saved_env = {
            k: os.environ.get(k)
            for k in ("INFERENCE_ENGINE", "INFERENCE_BASE_URL", "AGENT_RUNTIME", "HERMES_API_KEY", "GAIA_API_KEY")
        }
        saved_settings = server._load_box_settings()
        saved_server_attrs = (server.INFERENCE_ENGINE, server.AGENT_RUNTIME, server.HERMES_API_KEY, server.AGENTS)
        real_load_agents = server.load_agents

        def _load_agents_with_app():
            res = real_load_agents()
            res["sample_app_agent"] = {
                "id": "sample_app_agent",
                "name": "Notes Agent",
                "description": "Bundled app agent",
                "icon": "📝",
                "keywords": [],
                "tools": [],
                "plugins": None,
                "runtime": "native",
                "license": "",
                "optional": False,
                "install_compose": "",
                "endpoint": "",
                "system_prompt": "",
                "skills": [],
                "source_app": "notes",
                "source_app_name": "Notes App",
                "enabled": True,
            }
            return res

        try:
            with mock.patch.object(sys_router, "_snapshot_docker_containers", side_effect=_live_snap), \
                 mock.patch.object(runtime_manager, "_resolve_docker_snapshot", side_effect=_live_snap), \
                 mock.patch.object(runtime_manager, "_open_docker_client", side_effect=lambda timeout=30: _FakeDockerClient()), \
                 mock.patch.object(sys_router.requests, "get", side_effect=_fake_health_get), \
                 mock.patch.object(server, "_require_app_hub_session", return_value="admin"), \
                 mock.patch.object(server, "load_agents", side_effect=_load_agents_with_app):

                # 1. Agent categorization in /api/agents:
                # - Only GAIA runtime is installed among runtimes; general/hermes/openhands are available.
                # - User/profile agents (devops-assistant, research-analyst) remain installed on active runtime.
                agents_res = self.client.get("/api/agents")
                self.assertEqual(agents_res.status_code, 200)
                agents_by_id = {a["id"]: a for a in agents_res.json()["agents"]}

                self.assertEqual(agents_by_id["general"]["agent_category"], "available")
                self.assertTrue(agents_by_id["general"]["requires_service"])
                self.assertFalse(agents_by_id["general"]["service_running"])
                self.assertEqual(agents_by_id["general"]["service_id"], "perfient-runtime")
                self.assertEqual(agents_by_id["devops-assistant"]["agent_category"], "installed")
                self.assertFalse(agents_by_id["devops-assistant"]["requires_service"])
                self.assertTrue(agents_by_id["devops-assistant"]["service_running"])
                self.assertEqual(agents_by_id["devops-assistant"]["docker_status"], "runs on gaia")
                self.assertEqual(agents_by_id["research-analyst"]["agent_category"], "installed")
                self.assertFalse(agents_by_id["research-analyst"]["requires_service"])
                self.assertEqual(agents_by_id["research-analyst"]["docker_status"], "runs on gaia")
                self.assertEqual(agents_by_id["gaia"]["agent_category"], "installed")
                self.assertTrue(agents_by_id["gaia"]["requires_service"])
                self.assertTrue(agents_by_id["gaia"]["service_running"])
                self.assertEqual(agents_by_id["hermes"]["agent_category"], "available")
                self.assertTrue(agents_by_id["hermes"]["requires_service"])
                self.assertFalse(agents_by_id["hermes"]["service_running"])
                self.assertEqual(agents_by_id["openhands"]["agent_category"], "available")
                self.assertEqual(agents_by_id["sample_app_agent"]["agent_category"], "app")

                # 2. Runtime categorization in /api/system/runtime
                rt_res = self.client.get("/api/system/runtime")
                self.assertEqual(rt_res.status_code, 200)
                rt_body = rt_res.json()
                self.assertEqual(rt_body["active_inference_id"], "lemonade-server")
                self.assertEqual(rt_body["active_agent_service_id"], "gaia-runtime")
                rt_by_id = {r["id"]: r for r in rt_body["runtimes"]}
                self.assertEqual(rt_by_id["lemonade-server"]["runtime_group"], "installed_inference")
                self.assertEqual(rt_by_id["llama-cpp-server"]["runtime_group"], "available_inference")
                self.assertEqual(rt_by_id["ollama-server"]["runtime_group"], "available_inference")
                self.assertEqual(rt_by_id["vllm-server"]["runtime_group"], "available_inference")
                self.assertEqual(rt_by_id["gaia-runtime"]["runtime_group"], "others")
                self.assertEqual(rt_by_id["hermes-runtime"]["runtime_group"], "others")

                # 3. Installing hermes-runtime stops gaia (single agent service) and wires to lemonade
                inst_hermes = self.client.post("/api/system/runtime/hermes-runtime/install")
                self.assertEqual(inst_hermes.status_code, 200)
                inst_hermes_body = inst_hermes.json()
                self.assertEqual(inst_hermes_body["stopped_services"], ["gaia-runtime"])
                self.assertEqual(containers_map["gaia"].status, "exited")
                self.assertEqual(containers_map["hermes"].status, "running")
                self.assertIn("OPENAI_BASE_URL=http://lemonade:13305/v1", containers_map["hermes"].attrs["Config"]["Env"])
                self.assertTrue(os.environ.get("HERMES_API_KEY"))
                self.assertIn(("hermes", ["hermes"]), networks_map["perfient-gaia-backend"].connected)

                agents_after_hermes = {a["id"]: a for a in self.client.get("/api/agents").json()["agents"]}
                self.assertEqual(agents_after_hermes["hermes"]["agent_category"], "installed")
                self.assertTrue(agents_after_hermes["hermes"]["service_running"])
                self.assertEqual(agents_after_hermes["gaia"]["agent_category"], "available")
                self.assertFalse(agents_after_hermes["gaia"]["service_running"])

                # 4. Installing ollama-server stops lemonade (single inference service)
                inst_ollama = self.client.post("/api/system/runtime/ollama-server/install")
                self.assertEqual(inst_ollama.status_code, 200)
                self.assertEqual(inst_ollama.json()["stopped_services"], ["lemonade-server"])
                self.assertEqual(containers_map["lemonade"].status, "exited")
                self.assertEqual(containers_map["ollama"].status, "running")
                self.assertEqual(os.environ.get("INFERENCE_ENGINE"), "ollama")

                rt_after_ollama = self.client.get("/api/system/runtime").json()
                self.assertEqual(rt_after_ollama["active_inference_id"], "ollama-server")
                rt2 = {r["id"]: r for r in rt_after_ollama["runtimes"]}
                self.assertEqual(rt2["ollama-server"]["runtime_group"], "installed_inference")
                self.assertEqual(rt2["lemonade-server"]["runtime_group"], "available_inference")

                # 5. Activating perfient-runtime stops hermes and activates Perfient Assistant runtime
                inst_perfient = self.client.post("/api/system/runtime/perfient-runtime/install")
                self.assertEqual(inst_perfient.status_code, 200)
                self.assertEqual(inst_perfient.json()["stopped_services"], ["hermes-runtime"])
                self.assertEqual(containers_map["hermes"].status, "exited")
                self.assertEqual(os.environ.get("AGENT_RUNTIME"), "perfient")
                agents_after_native = {a["id"]: a for a in self.client.get("/api/agents").json()["agents"]}
                self.assertEqual(agents_after_native["general"]["agent_category"], "installed")
                self.assertTrue(agents_after_native["general"]["service_running"])
                self.assertEqual(agents_after_native["devops-assistant"]["agent_category"], "installed")
                self.assertEqual(agents_after_native["devops-assistant"]["docker_status"], "runs on perfient")
                self.assertEqual(agents_after_native["hermes"]["agent_category"], "available")
                self.assertFalse(agents_after_native["hermes"]["service_running"])

                # 6. Stopping perfient-runtime moves general (runtime) to Available while profile agents stay Installed
                stop_perfient = self.client.post("/api/system/runtime/perfient-runtime/stop")
                self.assertEqual(stop_perfient.status_code, 200)
                self.assertTrue(stop_perfient.json()["was_running"])
                agents_after_stop = {a["id"]: a for a in self.client.get("/api/agents").json()["agents"]}
                self.assertEqual(agents_after_stop["general"]["agent_category"], "available")
                self.assertFalse(agents_after_stop["general"]["service_running"])
                self.assertEqual(agents_after_stop["devops-assistant"]["agent_category"], "installed")

                # 7. Stopping an external runtime directly moves it to Available without silently starting native
                self.client.post("/api/system/runtime/hermes-runtime/install")
                stop_hermes = self.client.post("/api/system/runtime/hermes-runtime/stop")
                self.assertEqual(stop_hermes.status_code, 200)
                self.assertTrue(stop_hermes.json()["was_running"])
                self.assertEqual(containers_map["hermes"].status, "exited")
                agents_after_hermes_stop = {a["id"]: a for a in self.client.get("/api/agents").json()["agents"]}
                self.assertEqual(agents_after_hermes_stop["hermes"]["agent_category"], "available")
                self.assertEqual(agents_after_hermes_stop["general"]["agent_category"], "available")
        finally:
            runtime_manager._RUNTIME_INSTALL_JOBS.clear()
            for k, old_v in saved_env.items():
                if old_v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = old_v
            server.INFERENCE_ENGINE, server.AGENT_RUNTIME, server.HERMES_API_KEY, server.AGENTS = saved_server_attrs
            server._save_box_settings(saved_settings)

    def test_snapshot_docker_containers_handles_real_list_api_shape(self):
        """Ensure _snapshot_docker_containers handles Docker Engine summary dicts without ImageNotFound or State errors."""
        from unittest import mock
        import routers.system as sys_router

        class _SummaryContainer:
            def __init__(self, name: str, cid: str, status_prop: str, attrs: dict, broken_image: bool = False):
                self.name = name
                self.id = cid
                self.status = status_prop
                self.attrs = attrs
                self._broken_image = broken_image

            @property
            def image(self):
                if self._broken_image:
                    raise RuntimeError("404 Not Found: No such image sha256:b0101118")
                return self

        summary_containers = [
            _SummaryContainer(
                "core_os_backend",
                "abc123core",
                "running",
                {
                    "Id": "abc123core",
                    "Names": ["/core_os_backend"],
                    "Image": "perfientos-perfient-core-os",
                    "State": "running",
                    "Status": "Up About a minute",
                    "Labels": {"com.docker.compose.project": "perfientos", "com.docker.compose.service": "perfient-core-os"},
                },
            ),
            _SummaryContainer(
                "gaia",
                "def456gaia",
                "running",
                {
                    "Id": "def456gaia",
                    "Names": ["/gaia"],
                    "Image": "perfientos-gaia",
                    "State": "running",
                    "Status": "Up 27 hours (healthy)",
                    "Labels": {"com.docker.compose.project": "perfientos", "com.docker.compose.service": "gaia"},
                },
            ),
            _SummaryContainer(
                "perfient_web_gateway",
                "ghi789gw",
                "running",
                {
                    "Id": "ghi789gw",
                    "Names": ["/perfient_web_gateway"],
                    "Image": "sha256:b010111840398969510a7cb7b48fb9a3c6adec06c35e2a24d42c2610cf1b879f",
                    "State": "running",
                    "Status": "Up 27 hours (healthy)",
                    "Labels": {"com.docker.compose.project": "perfientos", "com.docker.compose.service": "perfient-web-gateway"},
                },
                broken_image=True,
            ),
        ]

        class _FakeClient:
            class _Containers:
                @staticmethod
                def list(all=True):
                    return summary_containers

            class _Images:
                @staticmethod
                def list(name=""):
                    return []

            containers = _Containers()
            images = _Images()

            @staticmethod
            def close():
                return None

        with mock.patch.object(sys_router, "_get_docker_client", return_value=_FakeClient()), \
             mock.patch.object(sys_router.socket, "gethostname", return_value="abc123core"):
            snap = sys_router._snapshot_docker_containers()

        self.assertTrue(snap["available"])
        self.assertEqual(snap["project"], "perfientos")
        self.assertIn("gaia", snap["by_name"])
        self.assertEqual(snap["by_name"]["gaia"]["status"], "running")
        self.assertEqual(snap["by_name"]["gaia"]["health"], "healthy")
        self.assertEqual(snap["by_name"]["gaia"]["compose_service"], "gaia")
        self.assertIn("perfient_web_gateway", snap["by_name"])

    def test_frontend_full_app_translations_coverage(self):
        """Language & Region German translations should cover full sidebar, Dashboard, App Hub, Workflows, Watchdog, and Chat."""
        settings_js = (REPO_ROOT / "frontend" / "js" / "settings.js").read_text(encoding="utf-8")
        hub_js = (REPO_ROOT / "frontend" / "js" / "hub.js").read_text(encoding="utf-8")
        for expected_de in (
            'nav_code: "Code-Studio"',
            'dash_metric_agents: "Aktive Agenten"',
            'hub_installed_agents: "Installierte Agenten"',
            'hub_available_agents: "Verfügbare Agenten"',
            'hub_installed_inference: "Installierte Inferenz"',
            'wf_title: "Workflows & Automatisierung"',
            'wd_emergency_stop: "🛑 NOT-STOPP"',
            'chat_placeholder: "Nachricht senden"',
            'loadDeviceLanguage();',
        ):
            self.assertIn(expected_de, settings_js)
        self.assertIn("hub_installed_agents", hub_js)
        self.assertIn("window.t", hub_js)

    def test_frontend_chat_markdown_rendering(self):
        """Assistant chat renderer must escape HTML and format bullets and **bold** headings cleanly."""
        chat_js = (REPO_ROOT / "frontend" / "js" / "chat.js").read_text(encoding="utf-8")
        style_css = (REPO_ROOT / "frontend" / "css" / "style.css").read_text(encoding="utf-8")
        self.assertIn("function renderChatMarkdown(", chat_js)
        self.assertIn("setAssistantBubbleContent(bubble, text)", chat_js)
        self.assertIn("setAssistantBubbleContent(streamBubble, streamedText)", chat_js)
        self.assertIn(".chat-markdown { white-space: normal;", style_css)

        node_bin = shutil.which("node")
        if node_bin:
            import subprocess
            start = chat_js.index("function _escapeChatHtml(")
            end = chat_js.index("function appendBubble(", start)
            snippet = chat_js[start:end]
            js_test = (
                snippet
                + "\nconst sample = 'Gerne erkläre ich Ihnen.\\n\\n*   **Grundprinzip:** Text <script>alert(1)</script>\\n*   **Verschränkung:** Mehr *kursiv*.';\n"
                + "const html = renderChatMarkdown(sample);\n"
                + "if (!html.includes('<ul>') || !html.includes('<li><strong>Grundprinzip:</strong>')) throw new Error('Missing bold list item: ' + html);\n"
                + "if (!html.includes('&lt;script&gt;')) throw new Error('HTML not escaped: ' + html);\n"
                + "if (!html.includes('<em>kursiv</em>')) throw new Error('Italic missing: ' + html);\n"
            )
            proc = subprocess.run([node_bin, "-e", js_test], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)

    def test_dashboard_deployed_agents_excludes_uninstalled_and_app_agents(self):
        """GET /api/dashboard/overview Deployed Agents should only list installed, non-app agents."""
        import routers.system as sys_router

        fake_agents = {
            "general": {
                "id": "general",
                "name": "Perfient Assistant",
                "description": "Default native agent",
                "icon": "zap",
                "runtime": "native",
                "enabled": True,
                "skills": [{"name": "s1"}],
            },
            "devops-assistant": {
                "id": "devops-assistant",
                "name": "DevOps & Infrastructure Assistant",
                "description": "Profile agent",
                "icon": "globe",
                "runtime": "native",
                "enabled": True,
                "skills": [],
            },
            "hermes": {
                "id": "hermes",
                "name": "Hermes Agent",
                "description": "Docker agent not started",
                "icon": "sparkles",
                "runtime": "docker",
                "enabled": True,
                "skills": [],
            },
            "comm-hub-agent": {
                "id": "comm-hub-agent",
                "name": "Communication Hub Agent",
                "description": "Bundled app agent",
                "icon": "mail",
                "runtime": "native",
                "source_app": "communication-hub",
                "enabled": True,
                "skills": [],
            },
        }
        empty_snap = {"available": True, "by_name": {}, "by_compose_service": {}}
        with patch.object(server, "load_agents", return_value=fake_agents), \
             patch.object(sys_router, "_snapshot_docker_containers", return_value=empty_snap):
            res = self.client.get("/api/dashboard/overview")

        self.assertEqual(res.status_code, 200, msg=res.text)
        data = res.json()
        returned_ids = [a["id"] for a in data.get("agents", [])]
        self.assertEqual(returned_ids, ["general", "devops-assistant"])
        self.assertNotIn("hermes", returned_ids)
        self.assertNotIn("comm-hub-agent", returned_ids)
        self.assertEqual(data["stats"]["agents_count"], 2)

    def test_runtime_install_pulls_latest_image_and_clipboard_fallback(self):
        """Runtime install should refresh :latest images with offline fallback and recreate stale containers; log modal uses HTTP-safe clipboard fallback."""
        from unittest.mock import MagicMock
        import core.runtime_manager as rm

        # 1. Stale stopped :latest container is recreated when pull yields a newer image ID
        stale_container = MagicMock()
        stale_container.name = "lemonade"
        stale_container.status = "exited"
        stale_container.attrs = {"State": {"Status": "exited"}, "Image": "sha256:old_2026_43_3"}

        new_container = MagicMock()
        new_container.name = "lemonade"
        new_container.status = "running"
        new_container.attrs = {"State": {"Status": "running", "Health": {"Status": "healthy"}}, "Image": "sha256:new_2026_44_1"}

        current_image_id = {"val": "sha256:old_2026_43_3"}

        def _get_image(_tag):
            img = MagicMock()
            img.id = current_image_id["val"]
            return img

        def _pull_image(_tag):
            current_image_id["val"] = "sha256:new_2026_44_1"
            return _get_image(_tag)

        fake_client = MagicMock()
        fake_client.images.get.side_effect = _get_image
        fake_client.images.pull.side_effect = _pull_image
        fake_client.containers.create.return_value = new_container
        fake_client.networks.get.side_effect = lambda _n: MagicMock()

        spec = rm.get_service_spec("lemonade-server")
        snap = {"available": True, "project": "perfientos", "by_name": {"lemonade": {"status": "exited", "compose_service": "lemonade"}}, "by_compose_service": {}}
        with patch.object(rm, "_resolve_docker_snapshot", return_value=snap), \
             patch.object(rm, "_stop_peer_services", return_value=[]), \
             patch.object(rm, "_find_container", return_value=stale_container), \
             patch.object(rm, "_apply_active_runtime_state"), \
             patch.object(rm, "_amd_gpu_run_kwargs", return_value={}):
            res = rm._execute_install_locked(fake_client, spec)

        self.assertTrue(res["ok"])
        fake_client.images.pull.assert_called_once_with("ghcr.io/lemonade-sdk/lemonade-server:latest")
        stale_container.remove.assert_called_once()
        fake_client.containers.create.assert_called_once()
        new_container.start.assert_called_once()

        # 2. Offline pull failure falls back safely to locally cached image
        offline_client = MagicMock()
        offline_client.images.get.side_effect = _get_image
        offline_client.images.pull.side_effect = RuntimeError("network unreachable")
        ready_img = rm._ensure_image_ready(offline_client, spec, pull_latest=True)
        self.assertEqual(ready_img, "ghcr.io/lemonade-sdk/lemonade-server:latest")

        # 3. Runtime logs copy uses HTTP-safe fallback inside the open dialog
        hub_js = (REPO_ROOT / "frontend" / "js" / "hub.js").read_text(encoding="utf-8")
        self.assertIn("async function copyTextToClipboard(", hub_js)
        self.assertIn("execCommand('copy')", hub_js)
        self.assertIn("await copyTextToClipboard(outputEl.textContent, dialog)", hub_js)

    def test_api_agents_resilient_to_docker_snapshot_and_enrichment_errors(self):
        """GET /api/agents must return HTTP 200 even if Docker snapshot or per-agent enrichment fails."""
        import routers.system as sys_router

        with patch.object(sys_router, "_snapshot_docker_containers", side_effect=RuntimeError("docker socket busy")):
            res = self.client.get("/api/agents")
        self.assertEqual(res.status_code, 200, msg=res.text)
        data = res.json()
        self.assertIn("agents", data)
        self.assertGreaterEqual(len(data["agents"]), 1)

        with patch.object(server, "_agent_plugin_access", side_effect=RuntimeError("plugin lookup error")):
            res_plug = self.client.get("/api/agents")
        self.assertEqual(res_plug.status_code, 200, msg=res_plug.text)
        self.assertGreaterEqual(len(res_plug.json()["agents"]), 1)

    def test_open_standards_skill_plugin_agent_importers_and_streamlined_modals(self):
        """Phase 4: Open-standard SKILL.md, MCP/OpenAPI, AGENT.md importers and simplified Create Hub modals."""
        import json as _json
        import zipfile
        from core.apps import security_gateway
        from core.apps.secrets_store import delete_app_secrets, get_app_secrets_decrypted
        from core.watchdog.service import watchdog_service

        # 1. Verify UI removed Step 1 & Step 2 from Create App window and updated Agent/Skill/Plugin modes
        hub_js = (REPO_ROOT / "frontend" / "js" / "hub.js").read_text(encoding="utf-8")
        index_html = (REPO_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("1. Agent Attachments &amp; Prompt", hub_js)
        self.assertNotIn("2. Universal Packaging (Standard OS Tools)", hub_js)
        self.assertIn("open-import-from-create-app", hub_js)
        self.assertIn("Connect MCP Server or OpenAPI Spec", hub_js)
        self.assertIn("Import Standard SKILL.md", hub_js)
        self.assertIn("Import AGENT.md or Connect External Agent", hub_js)
        self.assertNotIn("app-import-repo-url", index_html)
        self.assertNotIn("handleAppPackageDialogRepoInspect", hub_js)
        self.assertIn("app-policy-ai-bridge", index_html)
        self.assertIn("app-policy-secrets-list", index_html)

        # 2. Exercise open-standard importers against isolated temp directories
        tmp_dir = Path(tempfile.mkdtemp(prefix="perfient_open_std_"))
        orig_dirs = {
            "AGENTS_DIR": server.AGENTS_DIR,
            "SKILLS_DIR": server.SKILLS_DIR,
            "PLUGIN_MANIFEST_DIR": server.PLUGIN_MANIFEST_DIR,
        }
        try:
            agents_dir = tmp_dir / "agents"
            skills_dir = tmp_dir / "skills"
            plugins_dir = tmp_dir / "plugins"
            for d in (agents_dir, skills_dir, plugins_dir):
                d.mkdir(parents=True, exist_ok=True)
            (agents_dir / "general").mkdir(parents=True, exist_ok=True)
            server._write_manifest(agents_dir / "general" / "agent.yaml", {"id": "general", "name": "Perfient Assistant", "tools": ["read_storage"], "skills": []})

            server.AGENTS_DIR = agents_dir
            server.SKILLS_DIR = skills_dir
            server.PLUGIN_MANIFEST_DIR = plugins_dir
            server.AGENTS = server.load_agents()

            # A. Import SKILL.md via zip package (with bundled script dir)
            skill_zip = tmp_dir / "code-audit.zip"
            with zipfile.ZipFile(skill_zip, "w") as zf:
                zf.writestr("code-audit/SKILL.md", "---\nname: code-audit\ndescription: Audit source code cleanly\n---\nReview functions line by line.\n")
                zf.writestr("code-audit/scripts/check.py", "print('ok')\n")
            with open(skill_zip, "rb") as fh:
                sk_res = self.client.post(
                    "/api/extensions/import/skill",
                    data={"agent_id": "general"},
                    files={"file": ("code-audit.zip", fh, "application/zip")},
                )
            self.assertEqual(sk_res.status_code, 200, msg=sk_res.text)
            self.assertTrue((skills_dir / "code-audit.md").is_file())
            self.assertTrue((skills_dir / "code-audit" / "scripts" / "check.py").is_file())

            # B. Import MCP via mcp.json + OpenAPI via JSON
            mcp_res = self.client.post(
                "/api/extensions/import/plugin",
                json={"mcp_json": _json.dumps({"mcpServers": {"github-mcp": {"url": "https://api.githubcopilot.com/mcp/"}}})},
            )
            self.assertEqual(mcp_res.status_code, 200, msg=mcp_res.text)
            self.assertEqual(mcp_res.json()["id"], "github-mcp")
            self.assertTrue((plugins_dir / "github-mcp.yaml").is_file())

            oapi_res = self.client.post(
                "/api/extensions/import/plugin",
                json={
                    "openapi_spec": _json.dumps({
                        "openapi": "3.0.0",
                        "info": {"title": "Weather API"},
                        "servers": [{"url": "https://api.weather.example.com"}],
                        "paths": {"/forecast": {"get": {"operationId": "getForecast", "summary": "Fetch forecast"}}},
                    })
                },
            )
            self.assertEqual(oapi_res.status_code, 200, msg=oapi_res.text)
            self.assertEqual(oapi_res.json()["id"], "weather-api")
            self.assertTrue((plugins_dir / "weather-api.yaml").is_file())

            # C. Import external agent with RBAC admin_only & encrypted API key
            ag_res = self.client.post(
                "/api/extensions/import/agent",
                json={
                    "raw_text": "---\nname: Finance Analyst\ndescription: External CFO bot\n---\nBe concise.\n",
                    "external_endpoint": "https://agents.example.com/v1/chat/completions",
                    "external_api_key": "ext-secret-token-999",
                    "access_mode": "admin_only",
                },
            )
            self.assertEqual(ag_res.status_code, 200, msg=ag_res.text)
            self.assertEqual(ag_res.json()["id"], "finance-analyst")
            self.assertEqual(get_app_secrets_decrypted("agent:finance-analyst").get("EXTERNAL_API_KEY"), "ext-secret-token-999")
            with patch.object(security_gateway, "_has_registered_box_users", return_value=True), \
                 patch.object(security_gateway, "is_admin_user", side_effect=lambda u: u == "owner"):
                ok_user, code_user, _ = security_gateway.check_user_agent_access("regular", "finance-analyst")
                self.assertFalse(ok_user)
                self.assertEqual(code_user, 403)
                ok_admin, _, _ = security_gateway.check_user_agent_access("owner", "finance-analyst")
                self.assertTrue(ok_admin)
        finally:
            delete_app_secrets("agent:finance-analyst")
            watchdog_service.identities._identities.pop("finance-analyst", None) if hasattr(watchdog_service.identities, "_identities") else None
            server.AGENTS_DIR = orig_dirs["AGENTS_DIR"]
            server.SKILLS_DIR = orig_dirs["SKILLS_DIR"]
            server.PLUGIN_MANIFEST_DIR = orig_dirs["PLUGIN_MANIFEST_DIR"]
            server.AGENTS = server.load_agents()
            shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
