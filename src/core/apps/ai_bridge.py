"""
Brokered AI Gateway & Scoped Token Service for PerfientOS Apps.
Provides OpenAI (/api/apps-ai/v1) and Gemini (/api/apps-ai/v1beta) compatible endpoints
so unmodified external apps can call AI without ever holding real provider API keys.
Watchdog enforces ai_bridge_mode ("none" | "local_only" | "cloud_sanitized") per app.
"""
from __future__ import annotations

import json
import logging
import secrets
import threading
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from core.apps.models import AppPermissions
from core.apps.secrets_store import (
    _RESERVED_BRIDGE_TOKEN_KEY,
    delete_app_secrets,
    get_app_secrets_decrypted,
    set_app_secrets,
)

logger = logging.getLogger(__name__)

ai_bridge_router = APIRouter(prefix="/api/apps-ai", tags=["apps-ai-bridge"])

_TOKEN_LOCK = threading.Lock()
_TOKEN_INDEX: dict[str, str] = {}


def issue_app_ai_token(app_id: str) -> str:
    """Return an active scoped AI bridge token for app_id, minting one if missing."""
    existing = get_app_secrets_decrypted(app_id, include_reserved=True).get(_RESERVED_BRIDGE_TOKEN_KEY, "")
    if existing and existing.startswith(f"pf_app_{app_id}_"):
        with _TOKEN_LOCK:
            _TOKEN_INDEX[existing] = app_id
        return existing

    token = f"pf_app_{app_id}_{secrets.token_urlsafe(24)}"
    set_app_secrets(app_id, {_RESERVED_BRIDGE_TOKEN_KEY: token}, allow_reserved=True)
    with _TOKEN_LOCK:
        _TOKEN_INDEX[token] = app_id
    return token


def revoke_app_ai_token(app_id: str) -> None:
    """Revoke any issued AI bridge token for an app immediately."""
    with _TOKEN_LOCK:
        for tok in [t for t, aid in _TOKEN_INDEX.items() if aid == app_id]:
            _TOKEN_INDEX.pop(tok, None)
    try:
        set_app_secrets(app_id, {_RESERVED_BRIDGE_TOKEN_KEY: None}, allow_reserved=True)
    except Exception:
        pass


def verify_app_ai_token(token: str) -> tuple[str, AppPermissions] | None:
    """Validate a scoped pf_app_<app_id>_... token and return (app_id, AppPermissions)."""
    cleaned = (token or "").strip()
    if not cleaned.startswith("pf_app_"):
        return None

    with _TOKEN_LOCK:
        app_id = _TOKEN_INDEX.get(cleaned)

    if not app_id:
        # Derive app_id candidate from pf_app_<app_id>_<secret>
        remainder = cleaned[len("pf_app_"):]
        if "_" not in remainder:
            return None
        candidate_id, _ = remainder.rsplit("_", 1)
        stored = get_app_secrets_decrypted(candidate_id, include_reserved=True).get(_RESERVED_BRIDGE_TOKEN_KEY)
        if not stored or not secrets.compare_digest(stored, cleaned):
            return None
        app_id = candidate_id
        with _TOKEN_LOCK:
            _TOKEN_INDEX[cleaned] = app_id

    try:
        from core.apps.manager import app_manager

        app_info = app_manager.get_app(app_id)
        if not app_info or not app_info.enabled:
            return None
        stored = get_app_secrets_decrypted(app_id, include_reserved=True).get(_RESERVED_BRIDGE_TOKEN_KEY)
        if not stored or not secrets.compare_digest(stored, cleaned):
            with _TOKEN_LOCK:
                _TOKEN_INDEX.pop(cleaned, None)
            return None
        return app_id, app_info.permissions
    except Exception:
        return None


def _extract_bridge_token(request: Request, key: str | None = None) -> str:
    if key and key.strip():
        return key.strip()
    x_goog = request.headers.get("x-goog-api-key", "").strip()
    if x_goog:
        return x_goog
    x_api = request.headers.get("x-api-key", "").strip()
    if x_api:
        return x_api
    auth = request.headers.get("authorization", "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def _resolve_spa_app_id(request: Request) -> str:
    """Resolve app_id from X-Perfient-App-Id header or same-origin /apps/<id>/ Referer."""
    header_id = request.headers.get("x-perfient-app-id", "").strip()
    if header_id:
        return header_id
    referer = request.headers.get("referer", "").strip()
    if referer:
        try:
            from urllib.parse import urlparse

            path = urlparse(referer).path or ""
            if path.startswith("/apps/"):
                parts = path.split("/")
                if len(parts) >= 3 and parts[2]:
                    return parts[2].strip()
        except Exception:
            pass
    return ""


def _authorize_bridge_request(request: Request, key: str | None = None) -> tuple[str, AppPermissions]:
    token = _extract_bridge_token(request, key=key)
    verified = verify_app_ai_token(token) if token.startswith("pf_app_") else None
    app_id = ""
    perms: AppPermissions | None = None

    if verified:
        app_id, perms = verified
    else:
        candidate_id = _resolve_spa_app_id(request)
        if candidate_id:
            from core.apps.security_gateway import _get_app_policy, check_user_app_access, resolve_session_user

            policy = _get_app_policy(candidate_id)
            if policy is not None:
                enabled, _tier, candidate_perms = policy
                username = resolve_session_user(request)
                allowed, status_code, reason = check_user_app_access(
                    username, candidate_id, candidate_perms, enabled
                )
                if not allowed:
                    raise HTTPException(status_code=status_code, detail=reason)
                app_id = candidate_id
                perms = candidate_perms

    if not app_id or perms is None:
        raise HTTPException(status_code=401, detail="Invalid or revoked Perfient App AI Bridge token.")

    mode = (perms.ai_bridge_mode or "none").strip().lower()
    if mode == "none":
        try:
            from core.watchdog.audit.audit_logger import audit_logger
            from core.watchdog.schemas import SecuritySeverity

            audit_logger.log_policy_violation(
                agent_id=f"app:{app_id}",
                resource_or_tool="ai_bridge",
                reason="App attempted AI call while ai_bridge_mode is 'none'",
                violation_category="unauthorized_ai_bridge",
                severity=SecuritySeverity.HIGH,
            )
        except Exception:
            pass
        raise HTTPException(
            status_code=403,
            detail=f"AI Bridge access is disabled for app '{app_id}' (ai_bridge_mode='none').",
        )
    return app_id, perms


def _execute_bridged_completion(
    app_id: str,
    perms: AppPermissions,
    messages: list[dict[str, str]],
    *,
    system_prompt: str = "",
    temperature: float = 0.2,
    max_tokens: int = 1024,
    model_hint: str = "",
) -> tuple[str, str]:
    """Execute completion against local inference or PII-sanitized cloud router per policy."""
    import server

    mode = (perms.ai_bridge_mode or "local_only").strip().lower()
    model_used = model_hint or getattr(server, "CHAT_MODEL_NAME", "Qwen2.5-VL-7B-Instruct-GGUF")

    if mode == "cloud_sanitized":
        user_messages = [m for m in messages if m.get("role") != "system"]
        last_prompt = user_messages[-1]["content"] if user_messages else ""
        history = user_messages[:-1]
        collected: list[str] = []
        router_model = model_hint if model_hint.startswith(("byok/", "perfient/")) else getattr(
            server, "PERFIENT_ROUTER_DEFAULT_MODEL", "perfient/auto"
        )
        for event in server._stream_perfient_router(
            prompt=last_prompt,
            model_target=router_model,
            conversation_history=history,
            system_prompt=system_prompt or None,
            temperature=temperature,
            max_tokens=max_tokens,
            user_id=f"app:{app_id}",
        ):
            if event.get("type") == "chunk":
                collected.append(event.get("text", ""))
        content = "".join(collected)
        model_used = router_model
    else:
        content = server.llm_complete(
            system_prompt,
            messages,
            max_tokens=max_tokens,
            temperature=temperature,
            model=model_hint,
        )

    try:
        from core.watchdog.schemas import EventCategory
        from core.watchdog.service import watchdog_service

        watchdog_service.audit.log(
            category=EventCategory.APP_LIFECYCLE,
            action_attempted=f"App '{app_id}' AI bridge completion ({mode})",
            app_id=app_id,
            details={"model": model_used, "mode": mode},
        )
    except Exception:
        pass
    return content, model_used


class OpenAIChatBridgeRequest(BaseModel):
    model: str = ""
    messages: list[dict[str, Any]] = Field(default_factory=list)
    temperature: float = 0.2
    max_tokens: int = 1024
    stream: bool = False


def _handle_list_models(request: Request, key: str | None = None):
    app_id, perms = _authorize_bridge_request(request, key=key)
    import server

    local_model = getattr(server, "CHAT_MODEL_NAME", "Qwen2.5-VL-7B-Instruct-GGUF")
    return {
        "object": "list",
        "app_id": app_id,
        "ai_bridge_mode": perms.ai_bridge_mode,
        "data": [{"id": local_model, "object": "model", "owned_by": "perfient-box"}],
    }


def _handle_openai_chat(req: OpenAIChatBridgeRequest, request: Request, key: str | None = None):
    app_id, perms = _authorize_bridge_request(request, key=key)
    sys_parts: list[str] = []
    chat_msgs: list[dict[str, str]] = []
    for item in req.messages:
        role = str(item.get("role") or "user").strip().lower()
        raw_content = item.get("content")
        text = raw_content if isinstance(raw_content, str) else str(raw_content or "")
        if role == "system":
            sys_parts.append(text)
        else:
            chat_msgs.append({"role": role if role in {"user", "assistant"} else "user", "content": text})

    reply, model_used = _execute_bridged_completion(
        app_id,
        perms,
        chat_msgs,
        system_prompt="\n".join(sys_parts),
        temperature=req.temperature,
        max_tokens=req.max_tokens,
        model_hint=req.model,
    )
    created_ts = int(time.time())
    completion_id = f"chatcmpl-perfient-{created_ts}"

    if req.stream:
        def _sse_stream():
            chunk1 = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created_ts,
                "model": model_used,
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": reply}, "finish_reason": None}],
            }
            chunk2 = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created_ts,
                "model": model_used,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            }
            yield f"data: {json.dumps(chunk1)}\n\n"
            yield f"data: {json.dumps(chunk2)}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(_sse_stream(), media_type="text/event-stream")

    return {
        "id": completion_id,
        "object": "chat.completion",
        "created": created_ts,
        "model": model_used,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": reply},
                "finish_reason": "stop",
            }
        ],
    }


async def _handle_openai_embeddings(request: Request, key: str | None = None):
    _app_id, _perms = _authorize_bridge_request(request, key=key)
    body = await request.json()
    text_input = body.get("input", "")
    model_hint = str(body.get("model") or "").strip()

    import requests as http_requests
    import server

    embed_model = model_hint or getattr(server, "EMBEDDING_MODEL_NAME", "nomic-embed-text-v1.5-GGUF")
    for chat_url in server._local_llm_candidate_urls():
        emb_url = (
            chat_url[: -len("/chat/completions")] + "/embeddings"
            if chat_url.endswith("/chat/completions")
            else f"{chat_url.rstrip('/')}/embeddings"
        )
        try:
            resp = http_requests.post(
                emb_url,
                json={"model": embed_model, "input": text_input},
                timeout=15,
            )
            if resp.ok:
                return resp.json()
        except Exception:
            continue

    raise HTTPException(status_code=503, detail="Local embedding model unavailable.")


def _handle_ollama_tags(request: Request, key: str | None = None):
    _app_id, _perms = _authorize_bridge_request(request, key=key)
    import server

    local_model = getattr(server, "CHAT_MODEL_NAME", "Qwen2.5-VL-7B-Instruct-GGUF")
    return {
        "models": [
            {
                "name": local_model,
                "model": local_model,
                "details": {"family": "perfient-box"},
            }
        ]
    }


async def _handle_ollama_chat(request: Request, key: str | None = None):
    app_id, perms = _authorize_bridge_request(request, key=key)
    body = await request.json()
    sys_parts: list[str] = []
    chat_msgs: list[dict[str, str]] = []
    for item in body.get("messages") or []:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "user").strip().lower()
        content = str(item.get("content") or "")
        if role == "system":
            sys_parts.append(content)
        else:
            chat_msgs.append({"role": role if role in {"user", "assistant"} else "user", "content": content})

    opts = body.get("options") if isinstance(body.get("options"), dict) else {}
    temperature = float(opts.get("temperature", 0.2) or 0.2)
    max_tokens = int(opts.get("num_predict", 1024) or 1024)
    model_hint = str(body.get("model") or "")
    reply, model_used = _execute_bridged_completion(
        app_id,
        perms,
        chat_msgs,
        system_prompt="\n".join(sys_parts),
        temperature=temperature,
        max_tokens=max_tokens,
        model_hint=model_hint,
    )
    payload = {
        "model": model_used,
        "message": {"role": "assistant", "content": reply},
        "done": True,
    }
    if body.get("stream"):
        def _ndjson():
            yield json.dumps({"model": model_used, "message": {"role": "assistant", "content": reply}, "done": False}) + "\n"
            yield json.dumps({"model": model_used, "message": {"role": "assistant", "content": ""}, "done": True}) + "\n"

        return StreamingResponse(_ndjson(), media_type="application/x-ndjson")
    return payload


async def _handle_ollama_generate(request: Request, key: str | None = None):
    app_id, perms = _authorize_bridge_request(request, key=key)
    body = await request.json()
    prompt = str(body.get("prompt") or "")
    sys_prompt = str(body.get("system") or "")
    opts = body.get("options") if isinstance(body.get("options"), dict) else {}
    temperature = float(opts.get("temperature", 0.2) or 0.2)
    max_tokens = int(opts.get("num_predict", 1024) or 1024)
    model_hint = str(body.get("model") or "")
    reply, model_used = _execute_bridged_completion(
        app_id,
        perms,
        [{"role": "user", "content": prompt}],
        system_prompt=sys_prompt,
        temperature=temperature,
        max_tokens=max_tokens,
        model_hint=model_hint,
    )
    if body.get("stream"):
        def _ndjson():
            yield json.dumps({"model": model_used, "response": reply, "done": False}) + "\n"
            yield json.dumps({"model": model_used, "response": "", "done": True}) + "\n"

        return StreamingResponse(_ndjson(), media_type="application/x-ndjson")
    return {
        "model": model_used,
        "response": reply,
        "done": True,
    }


@ai_bridge_router.get("/v1/models")
def bridge_list_models(request: Request):
    return _handle_list_models(request)


@ai_bridge_router.get("/t/{token}/v1/models")
def bridge_list_models_with_token(token: str, request: Request):
    return _handle_list_models(request, key=token)


@ai_bridge_router.post("/v1/chat/completions")
def bridge_openai_chat(req: OpenAIChatBridgeRequest, request: Request):
    return _handle_openai_chat(req, request)


@ai_bridge_router.post("/t/{token}/v1/chat/completions")
def bridge_openai_chat_with_token(token: str, req: OpenAIChatBridgeRequest, request: Request):
    return _handle_openai_chat(req, request, key=token)


@ai_bridge_router.post("/v1/embeddings")
async def bridge_openai_embeddings(request: Request):
    return await _handle_openai_embeddings(request)


@ai_bridge_router.post("/t/{token}/v1/embeddings")
async def bridge_openai_embeddings_with_token(token: str, request: Request):
    return await _handle_openai_embeddings(request, key=token)


@ai_bridge_router.get("/api/tags")
def bridge_ollama_tags(request: Request):
    return _handle_ollama_tags(request)


@ai_bridge_router.get("/t/{token}/api/tags")
def bridge_ollama_tags_with_token(token: str, request: Request):
    return _handle_ollama_tags(request, key=token)


@ai_bridge_router.post("/api/chat")
async def bridge_ollama_chat(request: Request):
    return await _handle_ollama_chat(request)


@ai_bridge_router.post("/t/{token}/api/chat")
async def bridge_ollama_chat_with_token(token: str, request: Request):
    return await _handle_ollama_chat(request, key=token)


@ai_bridge_router.post("/api/generate")
async def bridge_ollama_generate(request: Request):
    return await _handle_ollama_generate(request)


@ai_bridge_router.post("/t/{token}/api/generate")
async def bridge_ollama_generate_with_token(token: str, request: Request):
    return await _handle_ollama_generate(request, key=token)


@ai_bridge_router.post("/v1beta/models/{model_name}:generateContent")
async def bridge_gemini_generate(model_name: str, request: Request, key: str | None = None):
    app_id, perms = _authorize_bridge_request(request, key=key)
    body = await request.json()
    sys_inst = ""
    raw_sys = body.get("systemInstruction") or body.get("system_instruction")
    if isinstance(raw_sys, dict):
        sys_inst = "\n".join(str(p.get("text") or "") for p in (raw_sys.get("parts") or []) if isinstance(p, dict))

    chat_msgs: list[dict[str, str]] = []
    for entry in body.get("contents") or []:
        if not isinstance(entry, dict):
            continue
        role = "assistant" if entry.get("role") == "model" else "user"
        parts_text = "\n".join(str(p.get("text") or "") for p in (entry.get("parts") or []) if isinstance(p, dict) and p.get("text"))
        if parts_text:
            chat_msgs.append({"role": role, "content": parts_text})

    gen_cfg = body.get("generationConfig") or {}
    reply, _model_used = _execute_bridged_completion(
        app_id,
        perms,
        chat_msgs,
        system_prompt=sys_inst,
        temperature=float(gen_cfg.get("temperature", 0.2) or 0.2),
        max_tokens=int(gen_cfg.get("maxOutputTokens", 1024) or 1024),
        model_hint="",
    )
    return {
        "candidates": [
            {
                "content": {"role": "model", "parts": [{"text": reply}]},
                "finishReason": "STOP",
                "index": 0,
            }
        ],
        "modelVersion": model_name,
    }


def _extract_anthropic_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
        return "\n".join(p for p in parts if p)
    return str(value or "")


@ai_bridge_router.post("/v1/messages")
async def bridge_anthropic_messages(request: Request):
    """Anthropic-compatible Messages API endpoint for external apps and SDKs."""
    app_id, perms = _authorize_bridge_request(request)
    body = await request.json()
    sys_prompt = _extract_anthropic_text(body.get("system") or "")
    chat_msgs: list[dict[str, str]] = []
    for entry in body.get("messages") or []:
        if not isinstance(entry, dict):
            continue
        role = str(entry.get("role") or "user").strip().lower()
        text = _extract_anthropic_text(entry.get("content"))
        if text:
            chat_msgs.append({"role": role if role in {"user", "assistant"} else "user", "content": text})

    model_hint = str(body.get("model") or "")
    temperature = float(body.get("temperature", 0.2) or 0.2)
    max_tokens = int(body.get("max_tokens", 1024) or 1024)
    reply, model_used = _execute_bridged_completion(
        app_id,
        perms,
        chat_msgs,
        system_prompt=sys_prompt,
        temperature=temperature,
        max_tokens=max_tokens,
        model_hint=model_hint,
    )
    return {
        "id": f"msg_perfient_{int(time.time())}",
        "type": "message",
        "role": "assistant",
        "model": model_used,
        "content": [{"type": "text", "text": reply}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 0, "output_tokens": 0},
    }
