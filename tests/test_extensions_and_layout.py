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
        self.assertEqual(docs_files, {"CREATE_APP_KNOWLEDGE_BASE.md", "WORKFLOW_SPEC.md"})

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
            self.assertEqual(parsed["PERFIENT_LOCAL_DOMAIN"], "http://localhost")
            self.assertEqual(parsed["AGENT_RUNTIME"], "perfient")
            self.assertEqual(parsed["INFERENCE_ENGINE"], "llama-cpp")
            self.assertEqual(parsed["EMBEDDING_MODEL_NAME"], "nomic-embed-text-v1.5-GGUF")
            self.assertEqual(parsed["IMAGE_MODEL"], "FLUX.1-schnell")
            self.assertNotIn("LEMONADE_IMAGE_MODEL", parsed)
            self.assertNotIn("INFERENCE_BASE_URL", parsed)
            self.assertNotIn("CODE_STORAGE_HOST_PATH", parsed)
            self.assertNotIn("SEARXNG_VERSION", parsed)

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

            # 3. Interactive mode with AGENT_RUNTIME=hermes skips removed prompts & lists packaged models + App Hub
            custom_env = tmp_dir / ".env.interactive"
            custom_env.write_text("CUSTOM_TEAM_FLAG=enabled\n", encoding="utf-8")
            seen_prompts_hermes: list[str] = []
            seen_output_hermes: list[str] = []
            answers_hermes = iter([
                "http://perfientbox.local", # Step 1: PERFIENT_LOCAL_DOMAIN
                "https://mybox.example.com",# PERFIENT_PUBLIC_BASE_URL
                "example.com",              # PERFIENT_CUSTOM_APP_DOMAIN
                "hermes",                   # Step 2: AGENT_RUNTIME
                "",                         # accept auto-generated HERMES_API_KEY
                "llama-cpp",                # INFERENCE_ENGINE
                "Llama-3.3-70B",            # CHAT_MODEL_NAME
                "",                         # default EMBEDDING_MODEL_NAME
                "",                         # default IMAGE_MODEL
                "y",                        # configure OpenRouter?
                "or-key-test-123456",       # OPENROUTER_API_KEY
                "openai/gpt-4o",            # OPENROUTER_DEFAULT_MODEL
                "y",                        # Step 3: configure FRP tunnel?
                "frp.example.com",          # FRP_SERVER_ADDR
                "not-a-port",               # invalid FRP_SERVER_PORT (triggers retry)
                "7443",                     # valid FRP_SERVER_PORT
                "frp-secret-token-xyz",     # FRP_AUTH_TOKEN
                "mybox",                    # FRP_SUBDOMAIN
                "6022",                     # FRP_SSH_REMOTE_PORT
                "y",                        # Step 4: enable ENABLE_APPLIANCE_WATCHDOGS?
            ])

            def _capture_hermes(prompt: str) -> str:
                seen_prompts_hermes.append(prompt)
                return next(answers_hermes)

            collected = setup_mod.run_setup(
                custom_env,
                non_interactive=False,
                input_fn=_capture_hermes,
                print_fn=lambda *a, **kw: seen_output_hermes.append(" ".join(str(x) for x in a)),
            )
            joined_prompts = "\n".join(seen_prompts_hermes)
            for forbidden in ("SEARXNG_SECRET", "COOKIE_SECURE", "GAIA_API_KEY", "INFERENCE_BASE_URL", "CODE_STORAGE_HOST_PATH", "SEARXNG_VERSION"):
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
            self.assertIn("nomic-embed-text-v1.5-GGUF", joined_prompts)
            self.assertIn("FLUX.1-schnell", joined_prompts)
            self.assertIn("App Hub", joined_prompts)
            self.assertTrue(any("App Hub" in line for line in seen_output_hermes))

            saved = setup_mod.parse_env_file(custom_env)
            self.assertEqual(saved["COOKIE_SECURE"], "1")
            self.assertEqual(saved["PERFIENT_LOCAL_DOMAIN"], "http://perfientbox.local")
            self.assertEqual(saved["PERFIENT_PUBLIC_BASE_URL"], "https://mybox.example.com")
            self.assertEqual(saved["PERFIENT_CUSTOM_APP_DOMAIN"], "example.com")
            self.assertEqual(saved["AGENT_RUNTIME"], "hermes")
            self.assertEqual(len(saved["HERMES_API_KEY"]), 64)
            self.assertEqual(saved["GAIA_API_KEY"], "")
            self.assertEqual(saved["INFERENCE_ENGINE"], "llama-cpp")
            self.assertEqual(saved["CHAT_MODEL_NAME"], "Llama-3.3-70B")
            self.assertEqual(saved["EMBEDDING_MODEL_NAME"], "nomic-embed-text-v1.5-GGUF")
            self.assertEqual(saved["IMAGE_MODEL"], "FLUX.1-schnell")
            self.assertEqual(saved["OPENROUTER_API_KEY"], "or-key-test-123456")
            self.assertEqual(saved["OPENROUTER_DEFAULT_MODEL"], "openai/gpt-4o")
            self.assertEqual(saved["FRP_SERVER_ADDR"], "frp.example.com")
            self.assertEqual(saved["FRP_SERVER_PORT"], "7443")
            self.assertEqual(saved["FRP_AUTH_TOKEN"], "frp-secret-token-xyz")
            self.assertEqual(saved["FRP_SUBDOMAIN"], "mybox")
            self.assertEqual(saved["FRP_SSH_REMOTE_PORT"], "6022")
            self.assertEqual(saved["ENABLE_APPLIANCE_WATCHDOGS"], "1")
            self.assertEqual(saved["CUSTOM_TEAM_FLAG"], "enabled")
            self.assertEqual(
                setup_mod.compose_command_for(collected),
                "docker compose -f docker-compose.yml -f docker-compose.appliance.yml -f data/inference/llama-cpp/docker-compose.yml -f data/agents/hermes/docker-compose.yml --profile tunnel up -d --build",
            )

            # 4. Interactive mode with AGENT_RUNTIME=gaia prompts for GAIA_API_KEY only inside Step 2
            gaia_env = tmp_dir / ".env.gaia"
            seen_prompts_gaia: list[str] = []
            answers_gaia = iter([
                "", "", "",     # Step 1 defaults (domains only; COOKIE_SECURE=1 default)
                "gaia",         # Step 2: AGENT_RUNTIME
                "",             # accept auto-generated GAIA_API_KEY
                "lemonade",     # INFERENCE_ENGINE
                "", "", "", "n",# 3 packaged models + skip OpenRouter
                "n",            # Step 3: skip FRP tunnel
                "n",            # Step 4: skip appliance mode
            ])

            def _capture_gaia(prompt: str) -> str:
                seen_prompts_gaia.append(prompt)
                return next(answers_gaia)

            collected_gaia = setup_mod.run_setup(
                gaia_env,
                non_interactive=False,
                input_fn=_capture_gaia,
                print_fn=lambda *a, **kw: None,
            )
            gaia_idx = [i for i, p in enumerate(seen_prompts_gaia) if "GAIA_API_KEY" in p]
            agent_idx = [i for i, p in enumerate(seen_prompts_gaia) if "AGENT_RUNTIME" in p]
            self.assertEqual(len(gaia_idx), 1)
            self.assertGreater(gaia_idx[0], agent_idx[0])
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
                }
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


if __name__ == "__main__":
    unittest.main()
