"""
Chat, streaming completions, code sandbox execution, cloud LLM routing, and agent discovery router for Perfient Core.
"""
import ast
import json
import logging
import os
import re
import shlex
import time
import uuid
from pathlib import Path, PurePosixPath
from typing import Iterator

try:
    import yaml
except ImportError:
    yaml = None

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

import server
from core.config import (
    CHAT_MODEL_NAME,
    CODE_RUNNER_IMAGE,
    CODE_STORAGE_HOST_PATH,
    DATA_DIR,
    EMBEDDING_MODEL_NAME,
    GEMMA_LOGIC_MODEL,
    LOCAL_ROUTER_MODEL,
    QWEN_CODER_MODEL,
    QWEN_VL_MODEL,
)

router = APIRouter(tags=["chat"])


@router.get('/api/apps/chat/status')
def get_chat_status():
    return {"app": "chat", "status": "online", "agent": "business-analyst"}


class CodeFileChange(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    content: str = Field(max_length=2_000_000)


class CodeApplyRequest(BaseModel):
    project_path: str = Field(min_length=1, max_length=2048)
    files: list[CodeFileChange] = Field(min_length=1, max_length=50)
    user_approved: bool = False


class CodeExecuteRequest(BaseModel):
    project_path: str = Field(min_length=1, max_length=2048)
    command: str = Field(min_length=1, max_length=2000)
    user_approved: bool = False


class FrontierStreamRequest(BaseModel):
    prompt: str
    model_target: str
    conversation_history: list[dict] = Field(default_factory=list)
    system_prompt: str | None = None
    temperature: float | None = 0.3
    max_tokens: int | None = 2048


@router.get('/api/agents')
def list_agents():
    """List agents and the scan status of their skills (for the UI + auditing)."""
    from core.runtime_manager import enrich_agent_runtime_fields
    from routers.system import _snapshot_docker_containers

    agents_dict = server.load_agents()
    try:
        snap = _snapshot_docker_containers()
    except Exception as exc:
        logging.getLogger(__name__).warning("Docker snapshot failed while listing agents: %s", exc)
        snap = {
            "available": False,
            "project": "",
            "by_name": {},
            "by_project_service": {},
            "project_containers": [],
            "has_code_runner_image": False,
        }

    result_agents = []
    for a in agents_dict.values():
        aid = a.get("id", "")
        try:
            plugins_access = server._agent_plugin_access(aid)
        except Exception as exc:
            logging.getLogger(__name__).warning("Plugin access check failed for agent '%s': %s", aid, exc)
            plugins_access = []

        try:
            rt_fields = enrich_agent_runtime_fields(a, snap)
        except Exception as exc:
            logging.getLogger(__name__).warning("Runtime enrichment failed for agent '%s': %s", aid, exc)
            rt_fields = {
                "runtime": str(a.get("runtime") or "native"),
                "optional": bool(a.get("optional", False)),
                "install_compose": str(a.get("install_compose") or ""),
                "requires_service": False,
                "service_id": "",
                "service_running": a.get("enabled", True) is not False,
                "service_status": "online" if a.get("enabled", True) is not False else "offline",
                "docker_status": "unknown",
                "install_job": None,
                "agent_category": "app" if a.get("source_app") else ("installed" if a.get("enabled", True) is not False else "available"),
            }

        skills_payload = []
        for s in a.get("skills", []) or []:
            scan = s.get("scan") if isinstance(s.get("scan"), dict) else {}
            sname = s.get("name", "")
            skills_payload.append({
                "name": sname,
                "title": s.get("title", sname),
                "description": s.get("description", ""),
                "enabled": s.get("enabled", True),
                "body": s.get("body", ""),
                "tools": scan.get("tools", []),
                "triggers": scan.get("triggers", []),
                "issues": scan.get("issues", []),
            })

        result_agents.append({
            "id": aid,
            "name": a.get("name", aid),
            "description": a.get("description", ""),
            "icon": a.get("icon", "🤖"),
            "tools": a.get("tools", []),
            "keywords": a.get("keywords", []),
            "enabled": a.get("enabled", True),
            "source_app": a.get("source_app"),
            "source_app_name": a.get("source_app_name"),
            "instructions": a.get("system_prompt", ""),
            "plugins": plugins_access,
            "skills": skills_payload,
            **rt_fields,
        })

    return {"agents": result_agents}


def orchestrate_prompt_and_context(req: server.ChatRequest) -> dict:
    """Prompt engineering & context generation layer:
    1. Analyzes request intent and validates parameters
    2. Incorporates targeted folder, skill, agent, plugin, and file attachments
    3. Assembles prompt snapshot / context
    4. Automatically decides tools, skills, plugins, and specialist agent
    5. Queues executable sub-tasks
    """
    raw_prompt = (req.prompt or req.query or "").strip()
    prompt_lower = raw_prompt.lower()

    # 1. Intent & Mode Detection
    is_image = False
    img_keywords = r'\b(generate|create|render|draw|make|paint|produce|illustrate)\b.*\b(image|picture|photo|graphic|portrait|artwork|illustration|wallpaper|visual|video|clip|animation)\b'
    if re.search(img_keywords, prompt_lower) or prompt_lower.startswith(("draw ", "image of ", "generate image")):
        is_image = True

    code_keywords = r'\b(python|javascript|typescript|rust|golang|html|css|refactor|compile|traceback|syntaxerror|typeerror|importerror|dockerfile|docker\s+compose|powershell|bash\s+script|shell\s+script|git\s+(?:commit|push|pull|diff|rebase|merge|branch)|unit\s+test|pytest|write\s+(?:a\s+)?(?:script|code|function|class)|debug\s+(?:this|my|the)\s+(?:code|script|bug|error)|api\s+endpoint|sql\s+query|source\s+code|backend|frontend|regex)\b'
    _code_attachment_extensions = {
        ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java",
        ".c", ".cpp", ".cc", ".h", ".hpp", ".cs", ".rb", ".php", ".sh", ".bash",
        ".ps1", ".sql", ".html", ".css", ".scss", ".vue", ".svelte", ".kt", ".swift",
    }
    has_code_attachment = any(
        Path(att.name).suffix.lower() in _code_attachment_extensions
        for att in (req.attachments or [])
    )
    is_code = bool(req.project_context or re.search(code_keywords, prompt_lower) or has_code_attachment)

    if req.mode == "code":
        intent = "code_development"
        mode = "code"
    elif req.mode == "image":
        intent = "image_generation"
        mode = "image"
    elif is_image and not req.target_folder and not has_code_attachment:
        intent = "image_generation"
        mode = "image"
    elif is_code:
        intent = "code_development"
        mode = "code"
    elif any(kw in prompt_lower for kw in ["csv", "excel", "dataset", "analyze", "statistics", "chart", "metrics", "trend", "finance", "budget", "portfolio"]):
        intent = "data_analysis"
        mode = "chat"
    elif any(kw in prompt_lower for kw in ["search web", "google", "news", "latest", "lookup", "who is", "weather", "stock price"]):
        intent = "web_research"
        mode = "chat"
    elif req.target_folder or any(kw in prompt_lower for kw in ["files", "folder", "directory", "storage", "list files", "find file"]):
        intent = "file_inspection"
        mode = "chat"
    else:
        intent = "general_inquiry"
        mode = "chat"

    # 2. Specialist Agent Selection
    agent_id = "general"
    if req.target_agent:
        agent_id = req.target_agent
    elif req.agent and req.agent in server.AGENTS:
        agent_id = req.agent
    elif mode == "code" or intent == "code_development":
        agent_id = "coding" if "coding" in server.AGENTS else "general"
    elif intent == "data_analysis":
        agent_id = "finance" if "finance" in server.AGENTS else "general"
    elif intent == "web_research":
        agent_id = "research" if "research" in server.AGENTS else "general"
    elif req.agent:
        agent_id = req.agent

    agent_manifest = server.AGENTS.get(agent_id, server.AGENTS.get("general", {}))
    agent_info = {
        "id": agent_id,
        "name": agent_manifest.get("name", agent_id.capitalize()),
        "icon": agent_manifest.get("icon", "💬")
    }

    # 3. Context & Resource Assembly (Folder, Skill, Plugin)
    active_skills = [s.get("title", s.get("name", "Skill")) for s in agent_manifest.get("skills", []) if s.get("enabled", True)]
    if req.target_skill and req.target_skill not in active_skills:
        active_skills.append(req.target_skill)

    active_plugins = [p["name"] for p in server._agent_plugin_access(agent_id) if p.get("ready")]
    if req.target_plugin and req.target_plugin not in active_plugins:
        active_plugins.append(req.target_plugin)

    tools = []
    if mode == "image":
        tools = ["lemonade_image_generator", "vision_analyzer"]
    elif mode == "code":
        tools = ["code_project_snapshot", "code_apply", "code_execute", "filesystem_inspector"]
    elif intent == "web_research":
        tools = ["public_web_search", "url_scraper", "filesystem_inspector"]
    else:
        tools = ["filesystem_inspector", "read_storage", "document_search"]

    # 4. Folder Context Generation
    target_folder_path = req.target_folder or (req.project_path if mode == "code" else None)
    if not target_folder_path and mode != "code":
        req.project_path = None
    if target_folder_path:
        try:
            folder_dir = server._safe_data_path(target_folder_path)
            if folder_dir.is_dir():
                req.project_path = target_folder_path
                req.project_context = server._build_code_project_snapshot(folder_dir, request_text=raw_prompt)
                snapshot_text = server._format_code_project_context_for_prompt(req.project_context)
                raw_prompt = f"{raw_prompt}\n\n[Attached Folder Context: {target_folder_path}]\n{snapshot_text}"
        except Exception:
            pass

    # 5. SearXNG Technical Documentation & Error Research for Coding queries
    searxng_results = []
    if mode == "code":
        error_doc_match = re.search(
            r'\b(error|errors|exception|traceback|syntaxerror|typeerror|importerror|valueerror|bug|failed|failure|undefined|nullpointer|docs?|documentation|api|sdk|reference|tutorial|library|module|package|version|pip|npm)\b',
            prompt_lower
        )
        if error_doc_match or "how to" in prompt_lower or "how do i" in prompt_lower:
            try:
                clean_terms = re.sub(r'[^\w\s\.\-\#\+]', ' ', raw_prompt)
                search_terms = " ".join(clean_terms.split()[:10])
                if not any(k in search_terms.lower() for k in ["doc", "docs", "api", "error"]):
                    search_terms += " docs error"
                searxng_results = server._fetch_public_web_results(search_terms)
                if searxng_results:
                    snippets = []
                    for item in searxng_results[:3]:
                        snippets.append(f"- **{item['title']}** ({item['url']}):\n  {item['snippet']}")
                    raw_prompt = f"{raw_prompt}\n\n[SearXNG Technical Documentation & Error Research]\n" + "\n\n".join(snippets)
                    if "searxng_research" not in tools:
                        tools.append("searxng_research")
            except Exception as exc:
                logging.getLogger(__name__).warning("SearXNG lookup during code orchestration failed: %s", exc)

    # 6. Targeted Skill / Plugin injection
    if req.target_skill:
        raw_prompt = f"{raw_prompt}\n\n[Active Focused Skill: {req.target_skill}]"
    if req.target_plugin:
        raw_prompt = f"{raw_prompt}\n\n[Connected Plugin: {req.target_plugin}]"

    # Specialized local model assignment: respect explicit UI/API selection first,
    # then route Smart Router requests by workload (defaulting general chat to CHAT_MODEL_NAME).
    router_aliases = {"", "local", "auto", "smart", "none", "user.my-local-agent-router", LOCAL_ROUTER_MODEL}
    explicit_req_model = (req.model or "").strip()
    if explicit_req_model.lower() == "qwen-coder":
        explicit_req_model = QWEN_CODER_MODEL
    selected_dropdown = (getattr(req, "frontier_model", "") or "").strip()

    if explicit_req_model and explicit_req_model not in router_aliases and explicit_req_model.lower() not in {"local", "auto", "smart", "none", "user.my-local-agent-router"}:
        req.model = explicit_req_model
    elif (
        selected_dropdown
        and not _is_frontier_cloud_model(selected_dropdown)
        and selected_dropdown not in router_aliases
        and selected_dropdown.lower() not in {"local", "auto", "smart", "none", "gaia", "user.my-local-agent-router", "smart (local)"}
    ):
        req.model = QWEN_CODER_MODEL if selected_dropdown.lower() == "qwen-coder" else selected_dropdown
    else:
        default_chat_model = (
            os.environ.get("CHAT_MODEL_NAME")
            or getattr(server, "CHAT_MODEL_NAME", "")
            or CHAT_MODEL_NAME
        ).strip() or CHAT_MODEL_NAME
        if mode == "code" or agent_id == "coding" or intent in {"code_development", "code_engineering"}:
            req.model = QWEN_CODER_MODEL
        elif any(att.kind == "image" for att in (req.attachments or [])) or any(kw in prompt_lower for kw in ["mockup", "ui design", "extract text", "screenshot", "ocr", "visual"]):
            req.model = QWEN_VL_MODEL
        elif intent == "data_analysis" or any(kw in prompt_lower for kw in ["json", "schema", "reasoning", "logic", "breakdown", "step by step", "structured"]):
            req.model = GEMMA_LOGIC_MODEL
        else:
            req.model = default_chat_model

    req.prompt = raw_prompt
    req.mode = mode
    req.agent = agent_id

    # 7. Structured Sub-tasks Queue
    target_name = (
        Path(target_folder_path).name if target_folder_path else
        (req.target_skill or req.target_agent or req.target_plugin or "workspace")
    )
    is_cloud_model = _is_frontier_cloud_model((getattr(req, "frontier_model", "") or "").strip())
    needs_model_warmup = (not is_cloud_model) and bool(
        getattr(server, "is_local_model_idle", lambda: False)()
    )
    raw_model = (getattr(req, "model", "") or "").strip()
    if raw_model and raw_model.lower() not in {"local", "none", "auto", "smart", "gaia", "user.my-local-agent-router"}:
        warmup_model_label = raw_model
    else:
        warmup_model_label = (
            (os.environ.get("CHAT_MODEL_NAME") or "").strip()
            or getattr(server, "CHAT_MODEL_NAME", "")
            or "local model"
        )

    if mode == "code":
        tasks = [
            {
                "id": 1,
                "description": f"Analyze technical requirements and review project context with {agent_info['name']}",
                "status": "done"
            },
            {
                "id": 2,
                "description": f"Inspect workspace ({target_name}), compilers and terminal execution sandbox",
                "status": "done" if needs_model_warmup else "running"
            },
            {
                "id": 3,
                "description": f"Query SearXNG for API docs & error resolution ({len(searxng_results)} result(s) loaded)" if searxng_results else "Synthesize solution with Qwen 2.5 Coder",
                "status": "pending"
            },
            {
                "id": 4,
                "description": "Prepare validated terminal commands and reviewable PERFIENT_FILE patches",
                "status": "pending"
            }
        ]
    else:
        tasks = [
            {
                "id": 1,
                "description": f"Analyze intent ({intent.replace('_', ' ').title()}) and parse requirements",
                "status": "done"
            },
            {
                "id": 2,
                "description": f"Assemble context from {len(req.attachments)} file(s), targeted resource ({target_name}), and active tools",
                "status": "done" if needs_model_warmup else "running"
            },
            {
                "id": 3,
                "description": f"Execute synthesis and reasoning with {agent_info['name']}",
                "status": "pending"
            },
            {
                "id": 4,
                "description": "Evaluate results and formulate proactive follow-up recommendations",
                "status": "pending"
            }
        ]

    if needs_model_warmup:
        tasks.insert(
            2,
            {
                "id": 3,
                "stage": "warmup",
                "description": f"Warm up local model ({warmup_model_label}) from idle state",
                "status": "running",
            },
        )
        for idx, task in enumerate(tasks, start=1):
            task["id"] = idx

    return {
        "intent": intent,
        "mode": mode,
        "agent": agent_info,
        "skills": active_skills[:5],
        "plugins": active_plugins[:5],
        "tools": tools,
        "target_folder": target_folder_path,
        "model_warmup": needs_model_warmup,
        "tasks": tasks
    }


def generate_follow_up_suggestions(prompt: str, content: str, intent: str, plan: dict) -> list[dict]:
    short_prompt = (prompt or "this task").split("\n")[0][:60].strip()
    suggestions = [
        {
            "type": "automation",
            "icon": "⏰",
            "title": "Schedule Automation",
            "prompt": f"Schedule an automated cron job to run this task regularly: \"{short_prompt}\"",
            "action": "prefill_chat"
        },
        {
            "type": "reminder",
            "icon": "🔔",
            "title": "Set Reminder",
            "prompt": f"Set a reminder tomorrow at 9 AM to follow up on: \"{short_prompt}\"",
            "action": "prefill_chat"
        }
    ]
    if intent == "code_development":
        suggestions.append({
            "type": "deep_dive",
            "icon": "🧪",
            "title": "Add Unit Tests & Edge Cases",
            "prompt": "Write automated unit tests and identify edge cases for this implementation.",
            "action": "prefill_chat"
        })
        suggestions.append({
            "type": "skill_plugin",
            "icon": "💻",
            "title": "Open in Code Studio",
            "action": "open_code_app",
            "prompt": "Open this workspace in Code Studio"
        })
    elif intent == "image_generation":
        suggestions.append({
            "type": "deep_dive",
            "icon": "🎨",
            "title": "Variations & High-Res",
            "prompt": f"Generate 3 creative visual variations of this image with cinematic lighting: \"{short_prompt}\"",
            "action": "prefill_chat"
        })
        suggestions.append({
            "type": "skill_plugin",
            "icon": "🖼️",
            "title": "Open in Media Generator",
            "action": "open_media_app",
            "prompt": "Explore image and video generator studio"
        })
    elif intent == "data_analysis":
        suggestions.append({
            "type": "deep_dive",
            "icon": "📊",
            "title": "Generate Visual Chart & Insights",
            "prompt": "Create a detailed breakdown table and summarize key statistical anomalies and trends.",
            "action": "prefill_chat"
        })
        suggestions.append({
            "type": "skill_plugin",
            "icon": "🧩",
            "title": "Add Missing Skill / Plugin",
            "action": "open_app_hub",
            "prompt": "Explore App Hub for data analysis plugins"
        })
    else:
        suggestions.append({
            "type": "deep_dive",
            "icon": "🔍",
            "title": "Dive Deeper",
            "prompt": f"Explain the key factors and background context behind this in greater depth.",
            "action": "prefill_chat"
        })
        suggestions.append({
            "type": "skill_plugin",
            "icon": "🧩",
            "title": "Add Missing Skill / Plugin",
            "action": "open_app_hub",
            "prompt": "Browse App Hub for specialized skills and plugins"
        })
    return suggestions


@router.post('/api/chat')
def chat(req: server.ChatRequest, request: Request = None):
    start_time = time.monotonic()
    orchestration = orchestrate_prompt_and_context(req)
    try:
        from core.apps.security_gateway import check_user_agent_access, resolve_session_user

        user = resolve_session_user(request)
        target_agent = (orchestration.get("agent") or {}).get("id") or "general"
        allowed, code, reason = check_user_agent_access(user, target_agent)
        if not allowed:
            raise HTTPException(status_code=code, detail=reason)
    except HTTPException:
        raise
    except Exception:
        pass
    result = server._chat_impl(req)
    duration = round(time.monotonic() - start_time, 2)
    result["duration_seconds"] = duration
    result["duration_formatted"] = f"{duration}s"
    for t in orchestration["tasks"]:
        t["status"] = "done"
    result["plan"] = orchestration
    content = result.get("content") or ""
    result["follow_up_suggestions"] = generate_follow_up_suggestions(req.prompt or "", content, orchestration["intent"], orchestration)
    return result


@router.post("/api/chat/frontier/stream")
def frontier_stream_post(req: FrontierStreamRequest, request: Request):
    """Direct endpoint to route a sanitized prompt via Perfient Router with real-time SSE token streaming."""
    from routers.billing import resolve_request_user
    user_id = resolve_request_user(request)

    def event_generator() -> Iterator[str]:
        yield "data: " + json.dumps({
            "type": "status",
            "status": "thinking",
            "message": f"Sanitizing locally & routing via Perfient Router ({req.model_target})…"
        }) + "\n\n"

        for event in server._stream_perfient_router(
            prompt=req.prompt,
            model_target=req.model_target,
            conversation_history=req.conversation_history,
            system_prompt=req.system_prompt,
            temperature=req.temperature,
            max_tokens=req.max_tokens,
            user_id=user_id,
        ):
            yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream; charset=utf-8",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@router.get('/api/chat/stream')
def chat_stream_get():
    raise HTTPException(status_code=405, detail='Use POST /api/chat/stream')


def _is_frontier_cloud_model(model_name: str) -> bool:
    if not model_name:
        return False
    m = model_name.strip().lower()
    if m in {"local", "none", "gaia", "my-local-agent-router", "user.my-local-agent-router", "smart (local)"}:
        return False
    if "gguf" in m or m.startswith("user."):
        return False
    if any(k in m for k in ["qwen2.5-coder", "qwen2.5-vl", "gemma-4", "nomic-embed", "flux.1-schnell"]):
        return False
    if m.startswith("byok/") or m.startswith("perfient/"):
        return True
    from ai.model_registry import model_registry
    return model_registry.is_router_model(model_name.strip())


@router.post('/api/chat/stream')
def chat_stream(req: server.ChatRequest, request: Request):
    start_time = time.monotonic()
    orchestration = orchestrate_prompt_and_context(req)
    try:
        from core.apps.security_gateway import check_user_agent_access, resolve_session_user

        user = resolve_session_user(request)
        target_agent = (orchestration.get("agent") or {}).get("id") or "general"
        allowed, code, reason = check_user_agent_access(user, target_agent)
        if not allowed:
            raise HTTPException(status_code=code, detail=reason)
    except HTTPException:
        raise
    except Exception:
        pass

    frontier_model = (req.frontier_model or "").strip()
    if _is_frontier_cloud_model(frontier_model):
        def frontier_events() -> Iterator[str]:
            yield "data: " + json.dumps({
                "type": "plan",
                "plan": orchestration
            }, ensure_ascii=False) + "\n\n"

            yield 'data: ' + json.dumps({
                "type": "status",
                "status": "thinking",
                "message": f"Sanitizing PII locally & connecting to {frontier_model}…"
            }) + '\n\n'

            prompt = (req.prompt or req.query or "").strip()
            if not prompt and not req.attachments:
                yield 'data: ' + json.dumps({"type": "error", "message": "No prompt provided."}) + '\n\n'
                return
            if not prompt:
                prompt = "Please analyze the attached file(s)."

            system_prompt = None
            if req.mode == "code":
                system_prompt = server._code_mode_system_prompt(req)

            history = []
            for item in (req.history or []):
                role = "user" if item.get("role") == "user" else "assistant"
                content = item.get("content", "")
                if content:
                    history.append({"role": role, "content": content})

            from routers.billing import resolve_request_user
            user_id = resolve_request_user(request)
            streamed_full_content = []
            router_meta = {}
            had_error = False
            for event in server._stream_perfient_router(
                prompt=prompt,
                model_target=frontier_model,
                conversation_history=history,
                system_prompt=system_prompt,
                user_id=user_id,
            ):
                if event.get("type") == "chunk":
                    streamed_full_content.append(event.get("text", ""))
                    yield 'data: ' + json.dumps(event, ensure_ascii=False) + '\n\n'
                elif event.get("type") == "error":
                    had_error = True
                    yield 'data: ' + json.dumps(event, ensure_ascii=False) + '\n\n'
                    return
                elif event.get("type") == "result":
                    router_meta = event.get("data") or {}
                else:
                    yield 'data: ' + json.dumps(event, ensure_ascii=False) + '\n\n'

            if had_error:
                return
            duration = round(time.monotonic() - start_time, 2)
            for t in orchestration["tasks"]:
                t["status"] = "done"
            full_text = router_meta.get("content") or "".join(streamed_full_content)
            suggestions = generate_follow_up_suggestions(prompt, full_text, orchestration["intent"], orchestration)
            yield 'data: ' + json.dumps({
                "type": "result",
                "data": {
                    "mode": req.mode,
                    "content": full_text,
                    "model": router_meta.get("model") or frontier_model,
                    "provider": router_meta.get("provider"),
                    "region_tag": router_meta.get("region_tag"),
                    "billing_mode": router_meta.get("billing_mode"),
                    "usage": router_meta.get("usage"),
                    "credits_used": router_meta.get("credits_used", 0),
                    "balance_remaining": router_meta.get("balance_remaining"),
                    "duration_seconds": duration,
                    "duration_formatted": f"{duration}s",
                    "plan": orchestration,
                    "follow_up_suggestions": suggestions,
                    "timestamp": int(time.time() * 1000)
                }
            }, ensure_ascii=False) + '\n\n'

        return StreamingResponse(
            frontier_events(),
            media_type="text/event-stream; charset=utf-8",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            }
        )

    def local_events() -> Iterator[str]:
        # Emit plan event first so UI renders the task queue & orchestration
        yield "data: " + json.dumps({
            "type": "plan",
            "plan": orchestration
        }, ensure_ascii=False) + "\n\n"

        warmup_marked_done = False
        for event_str in server._stream_chat_events(req):
            if event_str.startswith("data: "):
                try:
                    payload = json.loads(event_str[6:].strip())
                    if payload.get("type") == "chunk" and not warmup_marked_done:
                        for idx, task in enumerate(orchestration["tasks"]):
                            if task.get("stage") == "warmup" and task.get("status") == "running":
                                task["status"] = "done"
                                if (
                                    idx + 1 < len(orchestration["tasks"])
                                    and orchestration["tasks"][idx + 1].get("status") == "pending"
                                ):
                                    orchestration["tasks"][idx + 1]["status"] = "running"
                                warmup_marked_done = True
                                yield "data: " + json.dumps({
                                    "type": "plan",
                                    "plan": orchestration
                                }, ensure_ascii=False) + "\n\n"
                                break
                    if payload.get("type") == "result":
                        duration = round(time.monotonic() - start_time, 2)
                        data = payload.get("data") or {}
                        data["duration_seconds"] = duration
                        data["duration_formatted"] = f"{duration}s"
                        for t in orchestration["tasks"]:
                            t["status"] = "done"
                        data["plan"] = orchestration
                        content = data.get("content") or ""
                        data["follow_up_suggestions"] = generate_follow_up_suggestions(req.prompt or "", content, orchestration["intent"], orchestration)
                        payload["data"] = data
                        yield "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"
                        continue
                except Exception:
                    pass
            yield event_str

    return StreamingResponse(
        local_events(),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }
    )
