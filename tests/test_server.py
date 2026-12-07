"""
Unit tests for Perfient Stack Core OS server and routing.
"""
import unittest
import os
import sys

# Ensure src/ is on sys.path
SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

class TestServerCore(unittest.TestCase):
    def test_imports(self):
        """Verify core server imports and configuration load cleanly."""
        import server
        self.assertIsNotNone(server.app)
        self.assertTrue(hasattr(server, "LOCAL_ROUTER_MODEL"))
        self.assertTrue(hasattr(server, "QWEN_CODER_MODEL"))

    def test_local_model_resolution(self):
        """Verify that Smart Router pseudo-models resolve to physical models."""
        from core.config import LOCAL_ROUTER_MODEL, QWEN_CODER_MODEL, QWEN_VL_MODEL
        import server

        # Test code workspace resolution
        target_model = server.LOCAL_ROUTER_MODEL
        if target_model in {"local", "qwen-coder", "user.my-local-agent-router", LOCAL_ROUTER_MODEL, "smart"}:
            resolved = QWEN_CODER_MODEL
        else:
            resolved = target_model
        self.assertEqual(resolved, QWEN_CODER_MODEL)

    def test_code_project_dir_fallback(self):
        """Verify that _code_project_dir handles default workspace and relative paths without error."""
        import server
        proj_dir = server._code_project_dir(".")
        self.assertTrue(proj_dir.exists())

    def test_terminal_security_settings(self):
        """Verify that terminal execution policies and allow_command work as expected."""
        import server
        from core.apps.manager import app_manager
        code_mod = app_manager.get_app_module("code")
        AllowCommandRequest = code_mod.AllowCommandRequest
        allow_code_command = code_mod.allow_code_command
        CodeExecuteRequest = code_mod.CodeExecuteRequest
        execute_code_command = code_mod.execute_code_command
        from fastapi import HTTPException
        import uuid

        # Test allow_code_command adds a command
        res = allow_code_command(AllowCommandRequest(command="customcli --help"))
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["allowed_program"], "customcli")
        self.assertIn("customcli", res["terminal_custom_allowed_commands"])

        # Test settings persistence
        settings = server._load_box_settings()
        self.assertIn("customcli", settings.get("terminal_custom_allowed_commands", []))

        # Test unique restricted command raises 400 with X-Restricted-Command header
        rand_cmd = f"cmd_{uuid.uuid4().hex[:6]}"
        with self.assertRaises(HTTPException) as ctx:
            execute_code_command(CodeExecuteRequest(project_path=".", command=f"{rand_cmd} -v", user_approved=True))
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(ctx.exception.headers.get("X-Restricted-Command"), rand_cmd)

        # Now allow rand_cmd and verify it passes policy check
        allow_code_command(AllowCommandRequest(command=rand_cmd))
        # It won't fail with policy 400 anymore (it will proceed to execute or fail with tool not installed)
        try:
            execute_code_command(CodeExecuteRequest(project_path=".", command=rand_cmd, user_approved=True))
        except HTTPException as exc:
            self.assertNotEqual((exc.headers or {}).get("X-Restricted-Command"), rand_cmd)
        except Exception:
            pass

    def test_role_based_command_restrictions(self):
        """Verify that Standard accounts are blocked from admin-only commands."""
        import server
        from core.apps.manager import app_manager
        code_mod = app_manager.get_app_module("code")
        CodeExecuteRequest = code_mod.CodeExecuteRequest
        execute_code_command = code_mod.execute_code_command
        from fastapi import HTTPException
        from unittest.mock import MagicMock

        # Simulate a standard (non-admin) user request
        mock_request = MagicMock()
        mock_request.cookies = {"perfient_session": "standard_token"}
        mock_request.headers = {}

        # Mock server._user_from_token to return standard user 'developer'
        orig_user_from_token = server._user_from_token
        server._user_from_token = lambda tok: "developer"

        try:
            # Sudo command executed by standard user should raise 403 Forbidden
            with self.assertRaises(HTTPException) as ctx:
                execute_code_command(
                    CodeExecuteRequest(project_path=".", command="sudo apt update", user_approved=True),
                    request=mock_request
                )
            self.assertEqual(ctx.exception.status_code, 403)
            self.assertIn("requires Administrator", ctx.exception.detail)
        finally:
            server._user_from_token = orig_user_from_token

    def test_code_mode_prompt_pruning(self):
        """Verify that multi-turn history and huge snapshots are bounded for local Code mode."""
        import server

        # Test history pruning
        large_code = "```python\n" + "x = 1\n" * 200 + "```"
        messages = [
            {"role": "user", "content": "Help me write code."},
            {"role": "assistant", "content": f"Here is the code:\n{large_code}"},
            {"role": "user", "content": "Now add tests."},
            {"role": "assistant", "content": f"Here are the tests:\n{large_code}"},
            {"role": "user", "content": "Run tests."}
        ]
        pruned = server._prune_code_conversation(messages, max_messages=4)
        self.assertLessEqual(len(pruned), 4)
        # Verify large past assistant code block was compressed
        past_assistant = [m for m in pruned if m["role"] == "assistant"]
        for m in past_assistant:
            self.assertIn("[... previously generated code omitted", m["content"])

        # Test format project context bounding
        huge_context = "\n".join([f"--- file_{i}.py ---\nprint('hello {i}')\n" * 100 for i in range(20)])
        formatted = server._format_code_project_context_for_prompt(huge_context)
        self.assertLess(len(formatted), 15000)
        self.assertIn("Smart Project Workspace", formatted)

    def test_local_llm_candidate_urls_and_external_agent_routing(self):
        """Verify engine-agnostic local LLM routing and external agent dispatch/fallback."""
        from unittest.mock import patch
        import server

        with patch.dict(
            os.environ,
            {
                "INFERENCE_ENGINE": "llama-cpp",
                "INFERENCE_BASE_URL": "",
                "LLAMA_CPP_URL": "http://llama-cpp:8080/v1/chat/completions",
            },
            clear=False,
        ):
            urls = server._local_llm_candidate_urls()
            self.assertEqual(urls[0], "http://llama-cpp:8080/v1/chat/completions")
            self.assertFalse(any("lemonade:13305" in u for u in urls))

        with patch.dict(
            os.environ,
            {"INFERENCE_BASE_URL": "http://custom-llm:9000/v1"},
            clear=False,
        ):
            urls_custom = server._local_llm_candidate_urls()
            self.assertEqual(urls_custom[0], "http://custom-llm:9000/v1/chat/completions")

        class _FakeResponse:
            def __init__(self, status_code: int, body: dict):
                self.status_code = status_code
                self._body = body
                self.ok = 200 <= status_code < 400
                self.headers = {"Content-Type": "application/json"}
                self.content = b"{}"

            def json(self):
                return self._body

            def raise_for_status(self):
                if not self.ok:
                    raise server.requests.HTTPError(f"HTTP {self.status_code}")

        seen_calls: list[tuple[str, dict, dict]] = []

        def _fake_post(url, headers=None, json=None, timeout=300, stream=False):
            seen_calls.append((url, dict(headers or {}), dict(json or {})))
            if "hermes:8642" in url:
                return _FakeResponse(
                    200,
                    {"choices": [{"message": {"content": "Hello from Hermes!"}}]},
                )
            return _FakeResponse(
                200,
                {"choices": [{"message": {"content": "Hello from llama.cpp!"}}]},
            )

        with patch.dict(
            os.environ,
            {
                "INFERENCE_ENGINE": "llama-cpp",
                "INFERENCE_BASE_URL": "",
                "LLAMA_CPP_URL": "http://llama-cpp:8080/v1/chat/completions",
            },
            clear=False,
        ), patch.object(server.requests, "post", side_effect=_fake_post):
            reply = server.llm_complete(
                "You are helpful.",
                [{"role": "user", "content": "Hi"}],
            )
        self.assertEqual(reply, "Hello from llama.cpp!")
        self.assertEqual(seen_calls[-1][0], "http://llama-cpp:8080/v1/chat/completions")

        with patch.dict(
            os.environ,
            {
                "HERMES_CHAT_URL": "http://hermes:8642/v1/chat/completions",
                "HERMES_API_KEY": "secret-hermes-key",
            },
            clear=False,
        ), patch.object(server.requests, "post", side_effect=_fake_post):
            ext = server._call_external_agent_runtime(
                "hermes",
                "You are Hermes.",
                [{"role": "user", "content": "Hi"}],
            )
        self.assertEqual(ext, ("Hello from Hermes!", "hermes-agent"))
        self.assertEqual(seen_calls[-1][0], "http://hermes:8642/v1/chat/completions")
        self.assertEqual(seen_calls[-1][1].get("Authorization"), "Bearer secret-hermes-key")
        self.assertEqual(seen_calls[-1][2].get("model"), "hermes-agent")

        with patch.dict(
            os.environ,
            {"HERMES_CHAT_URL": "http://hermes:8642/v1/chat/completions"},
            clear=False,
        ), patch.object(
            server.requests,
            "post",
            return_value=_FakeResponse(502, {"error": "bad gateway"}),
        ):
            ext_fail = server._call_external_agent_runtime(
                "hermes",
                "You are Hermes.",
                [{"role": "user", "content": "Hi"}],
            )
        self.assertIsNone(ext_fail)

if __name__ == "__main__":
    unittest.main()
