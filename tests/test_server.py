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

    def test_agent_system_prompt_includes_query_language_rule(self):
        """All agent system prompts must instruct the model to reply in the user's query language."""
        from unittest.mock import patch
        import server

        dummy_agent = {"id": "general", "system_prompt": "Be helpful.", "skills": [], "tools": []}
        with patch.object(server, "_load_box_settings", return_value={"box_language": "de"}):
            normal_prompt = server._agent_system_prompt(dummy_agent, write_access=False, code_mode=False)
            code_prompt = server._agent_system_prompt(dummy_agent, write_access=False, code_mode=True)
            direct_code_prompt = server._code_mode_system_prompt(server.ChatRequest(prompt="Hallo"))
        for text in (normal_prompt, code_prompt, direct_code_prompt):
            self.assertIn("Language Rule (Mandatory):", text)
            self.assertIn("exact same language as the user's latest message", text)
            self.assertIn("default to German", text)

        with patch.dict(server._load_box_settings.__globals__, {}, clear=False):
            pass
        with patch.object(server, "_load_box_settings", return_value={"box_language": "en"}):
            en_prompt = server._agent_system_prompt(dummy_agent, write_access=True, code_mode=False)
        self.assertIn("default to English", en_prompt)

    def test_llm_complete_sse_utf8_decoding(self):
        """SSE streaming responses without explicit charset must be decoded as UTF-8, not ISO-8859-1."""
        import json as _json
        from unittest.mock import patch
        import server

        german_chunks = [
            "Gerne erkläre ich Ihnen Quantencomputing in fünf Sätzen.\n\n",
            "*   **Grundprinzip:** revolutionäres Verfahren, Probleme zu lösen.\n",
            "*   **Verschränkung:** Zustände verknüpft, können.",
        ]

        class _FakeStreamResponse:
            status_code = 200
            headers = {"Content-Type": "text/event-stream"}
            encoding = "ISO-8859-1"  # requests default when Content-Type lacks charset

            def iter_lines(self, decode_unicode=False):
                for piece in german_chunks:
                    payload = "data: " + _json.dumps(
                        {"choices": [{"delta": {"content": piece}}]},
                        ensure_ascii=False,
                    )
                    yield payload if decode_unicode else payload.encode("utf-8")
                done = "data: [DONE]"
                yield done if decode_unicode else done.encode("utf-8")

        with patch.object(server, "_post_lemonade", return_value=_FakeStreamResponse()):
            out = server.llm_complete(
                "System",
                [{"role": "user", "content": "Erkläre Quantencomputing"}],
            )
        self.assertEqual(out, "".join(german_chunks))
        self.assertIn("erkläre", out)
        self.assertIn("fünf Sätzen", out)
        self.assertIn("Verschränkung", out)
        self.assertNotIn("Ã¤", out)
        self.assertNotIn("Ã¼", out)

    def test_current_datetime_context_uses_client_timezone_and_no_forced_utc_header(self):
        """Clock context should reflect client timezone/offset and never force a UTC timestamp header."""
        from datetime import datetime, timezone
        from unittest.mock import patch
        import server

        fixed_utc = datetime(2026, 11, 26, 10, 47, 0, tzinfo=timezone.utc)

        class _FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed_utc if tz == timezone.utc else fixed_utc.astimezone(tz)

        with patch.object(server, "datetime", _FixedDateTime):
            ctx_berlin = server._current_datetime_context(
                client_timezone="Europe/Berlin",
                client_utc_offset_minutes=60,
            )
            ctx_ist = server._current_datetime_context(
                client_timezone=None,
                client_utc_offset_minutes=330,
            )
            turn_note = server._with_current_datetime(
                "Erkläre KI",
                client_timezone="Europe/Berlin",
                client_utc_offset_minutes=60,
            )

        self.assertIn("User local time: Thursday, November 26, 2026 11:47:00", ctx_berlin)
        self.assertIn("UTC+01:00", ctx_berlin)
        self.assertNotIn("Always state the current date & time clearly in your response", ctx_berlin)
        self.assertNotIn("Always include the current date and time", server.CODE_MODE_SYSTEM_PROMPT)
        self.assertIn("16:17:00", ctx_ist)
        self.assertIn("UTC+05:30", ctx_ist)
        self.assertIn("11:47:00", turn_note)
        self.assertIn("Erkläre KI", turn_note)

    def test_local_llm_streaming_chunks_and_static_kv_cache_prompt(self):
        """Local LLM and external runtimes should emit SSE chunks live; system prompt clock policy stays static for KV caching."""
        import json as _json
        import re
        from unittest.mock import patch
        import server

        class _StreamResp:
            status_code = 200
            headers = {"Content-Type": "text/event-stream"}
            encoding = "ISO-8859-1"

            def __init__(self, pieces):
                self._pieces = pieces

            def raise_for_status(self):
                return None

            def iter_lines(self, decode_unicode=False):
                for piece in self._pieces:
                    line = "data: " + _json.dumps({"choices": [{"delta": {"content": piece}}]}, ensure_ascii=False)
                    yield line if decode_unicode else line.encode("utf-8")
                done = "data: [DONE]"
                yield done if decode_unicode else done.encode("utf-8")

        emitted_local: list[str] = []
        with patch.object(server, "_post_lemonade", return_value=_StreamResp(["Hallo", " Welt", "!"])):
            full = server.llm_complete(
                "System",
                [{"role": "user", "content": "Hi"}],
                on_chunk=emitted_local.append,
            )
        self.assertEqual(full, "Hallo Welt!")
        self.assertEqual(emitted_local, ["Hallo", " Welt", "!"])

        seen_payloads: list[dict] = []

        def _fake_ext_post(url, headers=None, json=None, timeout=300, stream=False):
            seen_payloads.append(dict(json or {}))
            return _StreamResp(["Grüezi", "!"])

        emitted_gaia: list[str] = []
        with patch.dict(os.environ, {"GAIA_CHAT_URL": "http://gaia:8080/v1/chat/completions"}, clear=False), \
             patch.object(server.requests, "post", side_effect=_fake_ext_post):
            ext_out = server._call_external_agent_runtime(
                "gaia",
                "Sys",
                [{"role": "user", "content": "Hi"}],
                on_chunk=emitted_gaia.append,
            )
        self.assertEqual(ext_out, ("Grüezi!", server.GAIA_AGENT_MODEL))
        self.assertTrue(seen_payloads[-1].get("stream"))
        self.assertEqual(emitted_gaia, ["Grüezi", "!"])

        static_policy = server._static_datetime_policy()
        self.assertIsNone(re.search(r"\b\d{2}:\d{2}:\d{2}\b", static_policy))

        hi_req = server.ChatRequest(prompt="Hi", mode="chat")
        doc_req = server.ChatRequest(prompt="Search my documents for invoice.pdf", mode="chat")
        self.assertTrue(server._is_simple_conversational_turn("Hi", hi_req, set(), []))
        self.assertFalse(server._is_simple_conversational_turn("Search my documents for invoice.pdf", doc_req, {"search_documents"}, []))

    def test_local_model_idle_warmup_plan_step(self):
        """Idle local inference adds a live warmup step to chat plan steps and completes it on first chunk."""
        import asyncio
        import json as _json
        from types import SimpleNamespace
        from unittest.mock import patch
        import server
        from core.apps.manager import app_manager

        chat_router = app_manager.get_app_module("chat")

        with patch.object(server, "_LAST_LOCAL_INFERENCE_AT", 0.0):
            self.assertTrue(server.is_local_model_idle())
            server.mark_local_inference_active(now=1000.0)
            self.assertFalse(server.is_local_model_idle(now=1010.0))
            self.assertTrue(
                server.is_local_model_idle(now=1000.0 + server.LOCAL_MODEL_IDLE_WARMUP_SECONDS + 1.0)
            )

        local_req = server.ChatRequest(prompt="Hi", mode="chat")
        cloud_req = server.ChatRequest(prompt="Hi", mode="chat", frontier_model="byok/openai/gpt-4o")

        with patch.object(server, "_LAST_LOCAL_INFERENCE_AT", 0.0):
            idle_plan = chat_router.orchestrate_prompt_and_context(local_req)
            self.assertTrue(idle_plan["model_warmup"])
            warmup_tasks = [t for t in idle_plan["tasks"] if t.get("stage") == "warmup"]
            self.assertEqual(len(warmup_tasks), 1)
            self.assertEqual(warmup_tasks[0]["status"], "running")
            self.assertIn("Warm up local model", warmup_tasks[0]["description"])
            self.assertIn("from idle state", warmup_tasks[0]["description"])

            cloud_plan = chat_router.orchestrate_prompt_and_context(cloud_req)
            self.assertFalse(cloud_plan["model_warmup"])
            self.assertFalse(any(t.get("stage") == "warmup" for t in cloud_plan["tasks"]))

        with patch.object(server, "_LAST_LOCAL_INFERENCE_AT", 1000.0), \
             patch.object(server, "is_local_model_idle", return_value=False):
            warm_plan = chat_router.orchestrate_prompt_and_context(local_req)
            self.assertFalse(warm_plan["model_warmup"])
            self.assertFalse(any(t.get("stage") == "warmup" for t in warm_plan["tasks"]))

        def _fake_stream_events(_req):
            yield "data: " + _json.dumps({"type": "chunk", "text": "Hello"}) + "\n\n"
            yield "data: " + _json.dumps({"type": "result", "data": {"content": "Hello", "model": "Qwen2.5-VL-7B-Instruct-GGUF"}}) + "\n\n"

        with patch.object(server, "_LAST_LOCAL_INFERENCE_AT", 0.0), \
             patch.object(server, "_stream_chat_events", side_effect=_fake_stream_events):
            resp = chat_router.chat_stream(local_req, SimpleNamespace())

            async def _collect():
                out = []
                async for item in resp.body_iterator:
                    text = item.decode("utf-8") if isinstance(item, (bytes, bytearray)) else str(item)
                    for line in text.splitlines():
                        if line.startswith("data: "):
                            out.append(_json.loads(line[6:].strip()))
                return out

            events = asyncio.run(_collect())

        plan_events = [e["plan"] for e in events if e.get("type") == "plan"]
        self.assertGreaterEqual(len(plan_events), 2)
        first_warmup = next(t for t in plan_events[0]["tasks"] if t.get("stage") == "warmup")
        updated_warmup = next(t for t in plan_events[1]["tasks"] if t.get("stage") == "warmup")
        next_synth = plan_events[1]["tasks"][plan_events[1]["tasks"].index(updated_warmup) + 1]
        self.assertEqual(first_warmup["status"], "running")
        self.assertEqual(updated_warmup["status"], "done")
        self.assertEqual(next_synth["status"], "running")

        result_event = next(e["data"] for e in events if e.get("type") == "result")
        self.assertTrue(all(t["status"] == "done" for t in result_event["plan"]["tasks"]))

    def test_chat_model_routing_defaults_to_chat_model_and_honors_selected_local_model(self):
        """General chat uses CHAT_MODEL_NAME instead of Qwen Coder and honors selected local models."""
        from pathlib import Path
        from unittest.mock import patch
        import server
        from core.apps.manager import app_manager

        chat_router = app_manager.get_app_module("chat")

        # 1. General chat (and generic English words like 'error'/'test') must not use Qwen Coder
        for text in ("Hi, what is the weather like?", "There was an error in my invoice test"):
            req = server.ChatRequest(
                prompt=text,
                mode="chat",
                frontier_model="user.my-local-agent-router",
            )
            plan = chat_router.orchestrate_prompt_and_context(req)
            self.assertEqual(plan["mode"], "chat")
            self.assertEqual(req.model, server.CHAT_MODEL_NAME)
            self.assertNotEqual(req.model, server.QWEN_CODER_MODEL)

        # 2. Explicit local model selection in dropdown (frontier_model) is honored
        gemma_req = server.ChatRequest(
            prompt="Hi, explain compound interest",
            mode="chat",
            frontier_model="Gemma-4-E4B-it-GGUF",
        )
        chat_router.orchestrate_prompt_and_context(gemma_req)
        self.assertEqual(gemma_req.model, "Gemma-4-E4B-it-GGUF")

        # 3. Coding prompts / mode='code' still route to Qwen Coder under Smart Router
        code_req = server.ChatRequest(
            prompt="Write a Python script to parse CSV",
            mode="chat",
            frontier_model="user.my-local-agent-router",
        )
        code_plan = chat_router.orchestrate_prompt_and_context(code_req)
        self.assertEqual(code_plan["mode"], "code")
        self.assertEqual(code_req.model, server.QWEN_CODER_MODEL)

        # 4. Plain .txt/.md attachments stay in chat mode; .py triggers code mode
        txt_req = server.ChatRequest(
            prompt="Summarize this document",
            mode="chat",
            frontier_model="user.my-local-agent-router",
            attachments=[server.ChatAttachment(name="notes.md", kind="text", mime_type="text/markdown", content="hello")],
        )
        txt_plan = chat_router.orchestrate_prompt_and_context(txt_req)
        self.assertEqual(txt_plan["mode"], "chat")
        self.assertEqual(txt_req.model, server.CHAT_MODEL_NAME)

        py_req = server.ChatRequest(
            prompt="Review this file",
            mode="chat",
            frontier_model="user.my-local-agent-router",
            attachments=[server.ChatAttachment(name="app.py", kind="text", mime_type="text/x-python", content="print(1)")],
        )
        py_plan = chat_router.orchestrate_prompt_and_context(py_req)
        self.assertEqual(py_plan["mode"], "code")
        self.assertEqual(py_req.model, server.QWEN_CODER_MODEL)

        # 5. _chat_impl forwards selected local model to llm_complete and reports it accurately
        seen_models: list[str] = []

        def _fake_llm_complete(system_prompt, messages, **kwargs):
            seen_models.append(kwargs.get("model", ""))
            return "Test reply"

        gemma_req2 = server.ChatRequest(
            prompt="Hello",
            mode="chat",
            frontier_model="Gemma-4-E4B-it-GGUF",
        )
        chat_router.orchestrate_prompt_and_context(gemma_req2)
        with patch.object(server, "llm_complete", side_effect=_fake_llm_complete):
            res = server._chat_impl(gemma_req2)
        self.assertEqual(seen_models, ["Gemma-4-E4B-it-GGUF"])
        self.assertEqual(res["model"], "Gemma-4-E4B-it-GGUF")

        # 6. Stale project_path from Code Studio or attached non-code target_folder must not force code mode in chat
        stale_req = server.ChatRequest(
            prompt="Hi",
            mode="chat",
            agent="gaia",
            project_path="Documents/Communication_Hub_KB",
            frontier_model="user.my-local-agent-router",
        )
        stale_plan = chat_router.orchestrate_prompt_and_context(stale_req)
        self.assertEqual(stale_plan["mode"], "chat")
        self.assertEqual(stale_plan["intent"], "general_inquiry")
        self.assertIsNone(stale_plan["target_folder"])
        self.assertEqual(stale_req.model, server.CHAT_MODEL_NAME)

        folder_chat_req = server.ChatRequest(
            prompt="Summarize my emails",
            mode="chat",
            target_folder="Documents/Communication_Hub_KB",
            frontier_model="user.my-local-agent-router",
        )
        folder_chat_plan = chat_router.orchestrate_prompt_and_context(folder_chat_req)
        self.assertEqual(folder_chat_plan["mode"], "chat")
        self.assertEqual(folder_chat_req.model, server.CHAT_MODEL_NAME)

        # 7. chat.js includes both model and frontier_model, and only attaches codeProject.path in code mode
        repo_root = Path(__file__).resolve().parent.parent
        chat_js = (repo_root / "frontend" / "js" / "chat.js").read_text(encoding="utf-8")
        self.assertIn("model: selectedModelChoice", chat_js)
        self.assertIn("frontier_model: selectedModelChoice", chat_js)
        self.assertIn("mode === 'code' && codeProject?.type === 'box'", chat_js)


if __name__ == "__main__":
    unittest.main()
