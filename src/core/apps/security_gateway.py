"""
Zero-Trust App & Agent Security Gateway for PerfientOS.
Enforces OS-level authentication, multi-user RBAC, strict Content-Security-Policy (CSP),
and Watchdog audit logging at the HTTP/agent boundary — independent of app/agent code.
"""
from __future__ import annotations

from html import escape as _html_escape
import logging
import os
import re
import threading
from typing import Any
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from core.apps.models import AppPermissions, TrustTier

logger = logging.getLogger(__name__)

_APPS_PATH_RE = re.compile(r"^/apps/([a-z0-9][a-z0-9-_]{1,63})(?:/|$)")
_POLICY_LOCK = threading.Lock()
_POLICY_CACHE: dict[str, tuple[bool, str, AppPermissions]] = {}


def invalidate_policy_cache(app_id: str | None = None) -> None:
    """Clear cached security policies when an app is installed, toggled, uninstalled, or updated."""
    with _POLICY_LOCK:
        if app_id:
            _POLICY_CACHE.pop(app_id, None)
        else:
            _POLICY_CACHE.clear()


def _get_app_policy(app_id: str) -> tuple[bool, str, AppPermissions] | None:
    """Return (enabled, trust_tier, AppPermissions) for an installed app, or None."""
    with _POLICY_LOCK:
        cached = _POLICY_CACHE.get(app_id)
    if cached is not None:
        return cached

    try:
        from core.apps.manager import app_manager

        app_info = app_manager.get_app(app_id)
        if not app_info:
            return None
        entry = (
            bool(app_info.enabled),
            str(app_info.manifest.trust_tier or TrustTier.NATIVE_VERIFIED.value),
            app_info.permissions,
        )
        with _POLICY_LOCK:
            _POLICY_CACHE[app_id] = entry
        return entry
    except Exception as exc:
        logger.debug("Could not load app security policy for '%s': %s", app_id, exc)
        return None


def _has_registered_box_users() -> bool:
    """Return True if at least one user account exists in auth DB (or strict mode enabled)."""
    if os.environ.get("PERFIENT_STRICT_APP_AUTH", "").strip() == "1":
        return True
    try:
        import server

        with server._connect_auth_db() as conn:
            row = conn.execute("SELECT 1 FROM box_users LIMIT 1").fetchone()
            return row is not None
    except Exception:
        return False


def resolve_session_user(request: Any) -> str | None:
    """Resolve authenticated username from request cookie or Bearer token."""
    if request is None:
        return None
    try:
        import server

        cookies = getattr(request, "cookies", None) or {}
        headers = getattr(request, "headers", None) or {}
        token = cookies.get("perfient_session") if hasattr(cookies, "get") else None
        if not token and hasattr(headers, "get"):
            auth_header = headers.get("authorization", "") or ""
            if auth_header.startswith("Bearer "):
                token = auth_header[7:].strip()
        if token:
            return server._user_from_token(token)

        # Match server._require_app_hub_session local testclient / desktop mode fallback
        # unless strict auth testing or forwarded proxy headers are present.
        strict_auth = os.environ.get("PERFIENT_STRICT_APP_AUTH", "").strip() == "1"
        has_forwarded = bool(
            hasattr(headers, "get") and (headers.get("x-forwarded-for") or headers.get("x-real-ip"))
        )
        client = getattr(request, "client", None)
        client_host = getattr(client, "host", "") if client else ""
        if not strict_auth and not has_forwarded:
            if client_host == "testclient" or (
                os.environ.get("DESKTOP_MODE") == "1" and client_host in {"127.0.0.1", "localhost", "::1"}
            ):
                return "admin"
        return None
    except Exception:
        return None


def is_admin_user(username: str | None) -> bool:
    """Return True if username has box administrator privileges."""
    if not username:
        return False
    try:
        from routers.users import _get_admin_users

        return username in _get_admin_users()
    except Exception:
        return username in {"admin", "root"}


def _audit_denial(actor: str, resource: str, reason: str, category: str = "access_denied") -> None:
    try:
        from core.watchdog.audit.audit_logger import audit_logger
        from core.watchdog.schemas import SecuritySeverity

        audit_logger.log_policy_violation(
            agent_id=actor or "anonymous",
            resource_or_tool=resource,
            reason=reason,
            violation_category=category,
            severity=SecuritySeverity.HIGH,
        )
    except Exception:
        pass


def check_user_app_access(
    username: str | None,
    app_id: str,
    permissions: AppPermissions,
    enabled: bool,
) -> tuple[bool, int, str]:
    """Evaluate zero-trust authentication and RBAC access policy for an app."""
    if not enabled:
        return False, 403, f"App '{app_id}' is disabled or quarantined."

    access = permissions.access
    if access.require_auth and _has_registered_box_users():
        if not username:
            return False, 401, f"Authentication required to access app '{app_id}'."

        mode = (access.access_mode or "all_users").strip().lower()
        if mode == "admin_only":
            if not is_admin_user(username):
                return False, 403, f"Administrator privileges required to access app '{app_id}'."
        elif mode == "selected_users":
            allowed = {u.strip() for u in (access.allowed_users or []) if u and u.strip()}
            if not is_admin_user(username) and username not in allowed:
                return False, 403, f"User '{username}' is not authorized to access app '{app_id}'."

    return True, 200, "allowed"


def check_user_agent_access(username: str | None, agent_id: str) -> tuple[bool, int, str]:
    """Enforce RBAC and Watchdog suspension checks before invoking an agent."""
    if not agent_id:
        return True, 200, "allowed"

    source_app = "core"
    try:
        from core.watchdog.schemas import AgentLifecycleStatus
        from core.watchdog.service import watchdog_service

        identity = watchdog_service.identities.get_identity(agent_id)
        if identity:
            if identity.status in {AgentLifecycleStatus.SUSPENDED, AgentLifecycleStatus.DISABLED}:
                reason = f"Agent '{agent_id}' is {identity.status.value}."
                _audit_denial(username or "anonymous", f"agent:{agent_id}", reason, "agent_suspended")
                return False, 403, reason
            source_app = identity.application_id or "core"
            meta = identity.metadata or {}
            agent_mode = str(meta.get("access_mode") or "").strip().lower()
            if agent_mode and _has_registered_box_users():
                if not username:
                    return False, 401, f"Authentication required to invoke agent '{agent_id}'."
                if agent_mode == "admin_only" and not is_admin_user(username):
                    reason = f"Administrator privileges required to invoke agent '{agent_id}'."
                    _audit_denial(username, f"agent:{agent_id}", reason)
                    return False, 403, reason
                if agent_mode == "selected_users":
                    allowed = {u.strip() for u in (meta.get("allowed_users") or []) if u}
                    if not is_admin_user(username) and username not in allowed:
                        reason = f"User '{username}' is not authorized to invoke agent '{agent_id}'."
                        _audit_denial(username, f"agent:{agent_id}", reason)
                        return False, 403, reason
    except Exception as exc:
        logger.debug("Watchdog agent identity check skipped for '%s': %s", agent_id, exc)

    if source_app == "core":
        try:
            import server

            agent_meta = (getattr(server, "AGENTS", {}) or {}).get(agent_id) or {}
            source_app = agent_meta.get("source_app") or "core"
        except Exception:
            pass

    if source_app and source_app != "core":
        policy = _get_app_policy(source_app)
        if policy is not None:
            enabled, _tier, permissions = policy
            allowed, status_code, reason = check_user_app_access(username, source_app, permissions, enabled)
            if not allowed:
                _audit_denial(username or "anonymous", f"agent:{agent_id}", reason, "app_agent_access_denied")
                return False, status_code, reason

    return True, 200, "allowed"


def build_app_csp_header(permissions: AppPermissions) -> str:
    """Build a strict Content-Security-Policy header enforcing default-deny outbound connect-src."""
    font_hosts = [
        h.strip()
        for h in (permissions.access.csp_font_style_hosts or [])
        if h and h.strip() and "'" not in h and ";" not in h
    ]
    font_directive = " ".join(font_hosts)

    connect_sources = ["'self'"]
    for src in permissions.access.csp_connect_src or []:
        cleaned = src.strip()
        if cleaned and ";" not in cleaned and cleaned not in connect_sources:
            connect_sources.append(cleaned)

    if permissions.network.outbound:
        for host in permissions.network.allowed_hosts or []:
            cleaned = host.strip()
            if not cleaned or ";" in cleaned:
                continue
            origin = cleaned if cleaned.startswith(("http://", "https://", "wss://", "ws://")) else f"https://{cleaned}"
            if origin not in connect_sources:
                connect_sources.append(origin)

    style_src = f"'self' 'unsafe-inline' {font_directive}".strip()
    font_src = f"'self' data: {font_directive}".strip()
    connect_src = " ".join(connect_sources)

    return (
        f"default-src 'self'; "
        f"script-src 'self' 'unsafe-inline'; "
        f"style-src {style_src}; "
        f"font-src {font_src}; "
        f"img-src 'self' data: blob:; "
        f"connect-src {connect_src}; "
        f"object-src 'none'; "
        f"base-uri 'self'; "
        f"frame-ancestors 'self'"
    )


async def _inject_spa_bridge_if_html(response: Any, app_id: str, trust_tier: str = "") -> Any:
    """Inject Perfient's browser bridge script into 200 HTML app responses."""
    if getattr(response, "status_code", None) != 200:
        return response
    ctype = (response.headers.get("content-type") or "").lower()
    if "text/html" not in ctype or "content-encoding" in response.headers:
        return response

    raw_bytes = b""
    body_iter = getattr(response, "body_iterator", None)
    if body_iter is not None:
        chunks: list[bytes] = []
        async for chunk in body_iter:
            chunks.append(chunk if isinstance(chunk, (bytes, bytearray)) else str(chunk).encode("utf-8"))
        raw_bytes = b"".join(chunks)
    elif hasattr(response, "body") and response.body is not None:
        raw_bytes = bytes(response.body)
    elif getattr(response, "path", None):
        try:
            with open(response.path, "rb") as fh:
                raw_bytes = fh.read()
        except Exception:
            return response
    else:
        return response

    html_text = raw_bytes.decode("utf-8", errors="replace")
    if "perfient-app-bridge.js" not in html_text:
        if trust_tier == TrustTier.ISOLATED_CONTAINER.value:
            bridge_tag = (
                f'<script src="/js/perfient-app-bridge.js?v=2" '
                f'data-app-id="{_html_escape(app_id, quote=True)}" '
                f'data-trust-tier="isolated_container"></script>'
            )
            if re.search(r"<head\b", html_text, flags=re.IGNORECASE):
                html_text = re.sub(r"(<head\b[^>]*>)", rf"\1{bridge_tag}", html_text, count=1, flags=re.IGNORECASE)
            elif re.search(r"</head>", html_text, flags=re.IGNORECASE):
                html_text = re.sub(r"</head>", f"{bridge_tag}</head>", html_text, count=1, flags=re.IGNORECASE)
            elif re.search(r"<body\b", html_text, flags=re.IGNORECASE):
                html_text = re.sub(r"(<body\b[^>]*>)", rf"\1{bridge_tag}", html_text, count=1, flags=re.IGNORECASE)
            else:
                html_text = bridge_tag + html_text
        else:
            bridge_tag = f'<script src="/js/perfient-app-bridge.js" data-app-id="{_html_escape(app_id, quote=True)}"></script>'
            if re.search(r"</head>", html_text, flags=re.IGNORECASE):
                html_text = re.sub(r"</head>", f"{bridge_tag}</head>", html_text, count=1, flags=re.IGNORECASE)
            elif re.search(r"<body\b", html_text, flags=re.IGNORECASE):
                html_text = re.sub(r"(<body\b[^>]*>)", rf"\1{bridge_tag}", html_text, count=1, flags=re.IGNORECASE)
            else:
                html_text = bridge_tag + html_text

    new_resp = Response(
        content=html_text.encode("utf-8"),
        status_code=response.status_code,
        media_type="text/html",
    )
    items = response.headers.multi_items() if hasattr(response.headers, "multi_items") else response.headers.items()
    for k, v in items:
        if k.lower() in {"content-length", "content-type"}:
            continue
        new_resp.headers.append(k, v)
    return new_resp


async def enforce_app_security_middleware(request: Request, call_next):
    """Enforce zero-trust gateway auth, RBAC, and strict CSP headers on mounted /apps/<id>/ routes."""
    match = _APPS_PATH_RE.match(request.url.path)
    if not match:
        return await call_next(request)

    app_id = match.group(1)
    policy = _get_app_policy(app_id)
    if policy is None:
        return await call_next(request)

    enabled, trust_tier, permissions = policy
    username = resolve_session_user(request)
    allowed, status_code, reason = check_user_app_access(username, app_id, permissions, enabled)

    if not allowed:
        _audit_denial(username or "anonymous", f"/apps/{app_id}", reason)
        if status_code == 401:
            accept = (request.headers.get("accept") or "").lower()
            if "text/html" in accept:
                return RedirectResponse(f"/?next={quote(request.url.path)}", status_code=302)
        return JSONResponse({"detail": reason}, status_code=status_code)

    request.state.perfient_user = username
    response = await call_next(request)
    response = await _inject_spa_bridge_if_html(response, app_id, trust_tier=trust_tier)
    response.headers["Content-Security-Policy"] = build_app_csp_header(permissions)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Perfient-Trust-Tier"] = trust_tier
    return response
