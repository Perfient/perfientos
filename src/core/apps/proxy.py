"""
Auth-Gated Container Reverse Proxy for PerfientOS Apps.
Forwards authenticated HTTP requests under /apps/{app_id}/... to isolated app
containers while stripping spoofed identity headers and waking sleeping containers.
"""
from __future__ import annotations

from html import escape as _html_escape
import logging
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from core.apps.container_runner import container_app_runner
from core.apps.models import TrustTier

logger = logging.getLogger(__name__)

_HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
    "content-encoding",
    "accept-encoding",
}
_HTML_ROOT_ATTR_RE = re.compile(
    rb"""((?:src|href|action)=["'])/(?!/|apps/|js/perfient-app-bridge\.js)"""
)
_IMPORTMAP_ASSETS_RE = re.compile(rb'(["\'])/assets/')
_JSON_BASE_URL_RE = re.compile(rb'("baseURL"\s*:\s*)"/"')
_JSON_STATIC_URL_RE = re.compile(rb'("staticURL"\s*:\s*")/(?!/|apps/)')
_JS_LOCATION_ASSIGN_RE = re.compile(
    rb"""((?:\b(?:window|document)\.)?\blocation(?:\.href)?\s*=\s*["'])/(?!/|apps/)"""
)
_JS_LOCATION_CALL_RE = re.compile(
    rb"""((?:\b(?:window|document)\.)?\blocation\.(?:replace|assign)\(\s*["'])/(?!/|apps/)"""
)
_META_REFRESH_URL_RE = re.compile(
    rb"""(content=["'][^"']*?\burl\s*=\s*['"]?)/(?!/|apps/)""",
    re.IGNORECASE,
)
_REFERER_APP_RE = re.compile(r"^/apps/([a-z0-9][a-z0-9-_]{1,63})(?:/|$)")


def _rewrite_html_root_paths(html_bytes: bytes, app_id: str) -> bytes:
    """Prefix root-relative HTML src/href/action, JS location, meta refresh, JSON baseURL/staticURL, and /assets/ URLs."""
    prefix = f"/apps/{app_id}/".encode("utf-8")
    rewritten = _HTML_ROOT_ATTR_RE.sub(lambda m: m.group(1) + prefix, html_bytes)
    assets_prefix = f"/apps/{app_id}/assets/".encode("utf-8")
    rewritten = _IMPORTMAP_ASSETS_RE.sub(lambda m: m.group(1) + assets_prefix, rewritten)
    rewritten = _JSON_BASE_URL_RE.sub(lambda m: m.group(1) + b'"' + prefix + b'"', rewritten)
    rewritten = _JSON_STATIC_URL_RE.sub(lambda m: m.group(1) + prefix, rewritten)
    rewritten = _JS_LOCATION_ASSIGN_RE.sub(lambda m: m.group(1) + prefix, rewritten)
    rewritten = _JS_LOCATION_CALL_RE.sub(lambda m: m.group(1) + prefix, rewritten)
    rewritten = _META_REFRESH_URL_RE.sub(lambda m: m.group(1) + prefix, rewritten)
    return rewritten


def _rewrite_location_header(location: str, app_id: str, request: Request, container_host: str) -> str:
    """Scope root-relative and internal-host absolute redirects back under /apps/<app_id>/."""
    loc = str(location or "").strip()
    if not loc:
        return loc
    if loc.startswith("/") and not loc.startswith("//"):
        if loc.startswith(f"/apps/{app_id}"):
            return loc
        return f"/apps/{app_id}{loc}"

    parsed = urlparse(loc)
    if parsed.scheme in {"http", "https"} and parsed.hostname:
        loc_host = parsed.hostname.lower()
        internal_hosts = {container_host.lower(), "localhost", "127.0.0.1"}
        if request.url.hostname:
            internal_hosts.add(request.url.hostname.lower())
        for hdr in ("host", "x-forwarded-host"):
            raw = (request.headers.get(hdr) or "").split(",")[0].strip()
            if raw:
                internal_hosts.add(raw.split(":")[0].lower())
        if loc_host in internal_hosts:
            path = parsed.path or "/"
            if not path.startswith(f"/apps/{app_id}"):
                scoped = f"/apps/{app_id}{path}"
                if parsed.query:
                    scoped += f"?{parsed.query}"
                if parsed.fragment:
                    scoped += f"#{parsed.fragment}"
                return scoped
    return loc


def _format_elapsed(seconds: Any) -> str:
    try:
        secs = max(0, int(seconds))
    except Exception:
        return ""
    if secs < 60:
        return f"{secs}s"
    mins, rem = divmod(secs, 60)
    if mins < 60:
        return f"{mins}m {rem}s"
    hrs, rem_m = divmod(mins, 60)
    return f"{hrs}h {rem_m}m"


def _render_progress_html(app_name: str, heading: str, detail: str, info: dict | None = None) -> HTMLResponse:
    progress = (info or {}).get("progress") or {}
    step = progress.get("step")
    total = progress.get("total")
    pct = progress.get("percent")
    elapsed_str = _format_elapsed(progress.get("elapsed_seconds")) if progress.get("elapsed_seconds") is not None else ""
    logs_tail = str((info or {}).get("logs_tail") or "").strip()

    progress_block = ""
    meta_parts: list[str] = []
    if step and total and pct is not None:
        meta_parts.append(f"Step {int(step)} of {int(total)} ({int(pct)}%)")
    elif pct is not None:
        meta_parts.append(f"{int(pct)}%")
    if elapsed_str:
        meta_parts.append(f"Elapsed {elapsed_str}")
    if progress or logs_tail:
        meta_parts.append("Auto-refreshing every 3s")

    bar_html = ""
    if pct is not None:
        pct_clamped = max(0, min(100, int(pct)))
        bar_html = (
            "<div style='width:100%;height:8px;background:#e2e8f0;border-radius:999px;overflow:hidden;margin-bottom:8px;'>"
            f"<div style='width:{pct_clamped}%;height:100%;background:#0284c7;border-radius:999px;'></div>"
            "</div>"
        )
    if meta_parts or bar_html:
        caption = _html_escape(" · ".join(meta_parts)) if meta_parts else ""
        progress_block = (
            "<div style='max-width:560px;margin:18px auto 0;'>"
            f"{bar_html}"
            f"<div style='font-size:12.5px;color:#64748b;font-weight:500;'>{caption}</div>"
            "</div>"
        )

    logs_block = (
        "<pre style='text-align:left;background:#0f172a;color:#e2e8f0;padding:12px 14px;border-radius:8px;"
        "max-width:780px;max-height:360px;margin:16px auto 0;overflow:auto;font-size:12px;line-height:1.45;'>"
        f"{_html_escape(logs_tail)}</pre>"
        if logs_tail
        else ""
    )

    return HTMLResponse(
        content=(
            f"<!doctype html><html><head><title>{_html_escape(app_name)}</title>"
            "<meta http-equiv='refresh' content='3'></head>"
            "<body style='font-family:system-ui,sans-serif;padding:48px 24px;text-align:center;color:#0f172a;'>"
            f"<h2 style='margin-bottom:8px;'>{_html_escape(heading)}</h2>"
            f"<p style='color:#475569;max-width:640px;margin:0 auto;'>{_html_escape(detail)}</p>"
            f"{progress_block}"
            f"{logs_block}"
            "</body></html>"
        ),
        status_code=503,
    )


def _render_error_html(app_id: str, app_name: str, info: dict) -> HTMLResponse:
    status = str(info.get("status") or "error")
    detail = str(info.get("detail") or "Container could not start.")
    logs_tail = str(info.get("logs_tail") or "").strip()
    logs_block = (
        f"<pre style='text-align:left;background:#0f172a;color:#e2e8f0;padding:12px;border-radius:8px;"
        f"max-width:720px;margin:16px auto;overflow-x:auto;font-size:12px;'>{_html_escape(logs_tail)}</pre>"
        if logs_tail
        else ""
    )
    js_app_id = _html_escape(app_id, quote=True)
    return HTMLResponse(
        content=(
            f"<!doctype html><html><head><title>{_html_escape(app_name)} — Unavailable</title></head>"
            "<body style='font-family:system-ui,sans-serif;padding:48px 24px;text-align:center;color:#0f172a;'>"
            f"<h2 style='color:#b91c1c;margin-bottom:8px;'>{_html_escape(app_name)} could not start ({_html_escape(status)})</h2>"
            f"<p style='color:#475569;max-width:640px;margin:0 auto 16px;line-height:1.5;'>{_html_escape(detail)}</p>"
            f"{logs_block}"
            "<div style='display:flex;gap:10px;justify-content:center;margin-top:16px;'>"
            f"<button type='button' onclick=\"fetch('/api/apps/{js_app_id}/wake?rebuild=true',{{method:'POST'}}).then(()=>location.reload())\" "
            "style='background:#0284c7;color:#fff;border:none;border-radius:6px;padding:9px 16px;font-size:13px;font-weight:600;cursor:pointer;'>"
            "Retry Start Container</button>"
            "<a href='/' style='display:inline-block;background:#e2e8f0;color:#0f172a;text-decoration:none;border-radius:6px;padding:9px 16px;font-size:13px;font-weight:600;'>Back to App Hub</a>"
            "</div></body></html>"
        ),
        status_code=503,
    )


def _serve_static_fallback(
    app_id: str,
    app_info: Any,
    app_manager: Any,
    subpath: str,
    request: Request,
) -> Response | None:
    """Serve static frontend assets and self-heal mounts for non-container apps."""
    if not getattr(app_info, "path", None):
        return None
    frontend_dir = app_manager._resolve_frontend_dir(Path(app_info.path))
    if not frontend_dir or not frontend_dir.is_dir():
        return None

    if app_id not in app_manager._mounted_frontends or app_id not in app_manager._mounted_routers:
        try:
            app_manager.mount_app_routes(app_id, request.app)
        except Exception:
            pass

    if subpath == "" and not request.url.path.endswith("/"):
        qs = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(url=f"/apps/{app_id}/{qs}", status_code=307)

    raw_sub = str(subpath or "").replace("\\", "/")
    if "\x00" in raw_sub or raw_sub.startswith("/"):
        raise HTTPException(status_code=403, detail="Invalid app asset path.")
    clean_parts = [p for p in raw_sub.split("/") if p not in {"", "."}]
    if any(p == ".." for p in clean_parts):
        raise HTTPException(status_code=403, detail="Path traversal is forbidden.")

    root_resolved = frontend_dir.resolve()
    rel = "/".join(clean_parts)
    target = (frontend_dir / rel) if rel else frontend_dir
    try:
        resolved = target.resolve()
        resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Path escapes app frontend directory.") from exc

    if resolved.is_file():
        return FileResponse(resolved)
    if resolved.is_dir() and (resolved / "index.html").is_file():
        return FileResponse(resolved / "index.html")
    if rel and "." not in Path(rel).name and (frontend_dir / "index.html").is_file():
        return FileResponse(frontend_dir / "index.html")
    raise HTTPException(status_code=404, detail=f"Asset '{rel}' not found for app '{app_id}'.")


def create_container_proxy_router() -> APIRouter:
    """Create FastAPI router proxying isolated_container apps behind Zero-Trust auth middleware."""
    router = APIRouter(tags=["apps-container-proxy"])

    async def _proxy(app_id: str, subpath: str, request: Request) -> Response:
        from core.apps.manager import app_manager

        app_info = app_manager.get_app(app_id)
        if not app_info:
            raise HTTPException(status_code=404, detail=f"App '{app_id}' not found.")

        if str(app_info.manifest.trust_tier) != TrustTier.ISOLATED_CONTAINER.value:
            static_resp = _serve_static_fallback(app_id, app_info, app_manager, subpath, request)
            if static_resp is not None:
                return static_resp
            raise HTTPException(status_code=404, detail=f"No static or container route mounted for '{app_id}'.")

        if subpath == "" and not request.url.path.endswith("/") and request.method in {"GET", "HEAD"}:
            qs = f"?{request.url.query}" if request.url.query else ""
            return RedirectResponse(url=f"/apps/{app_id}/{qs}", status_code=307)

        app_name = str(app_info.manifest.name or app_id)
        awake, port = container_app_runner.ensure_container_awake(app_id)
        if not awake:
            info = container_app_runner.get_runtime_status(app_id)
            st = str(info.get("status") or "not_created")
            if st in {"building", "starting", "waking", "sleeping"}:
                heading = f"Waking up {app_name}…" if st in {"waking", "sleeping"} else f"Starting {app_name}…"
                detail = str(info.get("detail") or "Preparing isolated container runtime…")
                return _render_progress_html(app_name, heading, detail, info=info)
            return _render_error_html(app_id, app_name, info)

        container_app_runner.record_app_traffic(app_id)
        target_host = container_app_runner.container_name(app_id)
        clean_sub = subpath.lstrip("/")
        query = f"?{request.url.query}" if request.url.query else ""
        target_url = f"http://{target_host}:{port}/{clean_sub}{query}"

        fwd_headers = {
            k: v
            for k, v in request.headers.items()
            if k.lower() not in _HOP_BY_HOP_HEADERS and not k.lower().startswith("x-perfient-")
        }
        fwd_headers["Accept-Encoding"] = "identity"
        raw_forwarded_host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
        forwarded_host = raw_forwarded_host.split(",")[0].strip()
        if forwarded_host:
            fwd_headers["Host"] = forwarded_host
            fwd_headers["X-Forwarded-Host"] = forwarded_host
        else:
            fwd_headers["Host"] = f"localhost:{port}"
        forwarded_proto = request.headers.get("x-forwarded-proto") or request.url.scheme or "http"
        fwd_headers["X-Forwarded-Proto"] = forwarded_proto
        user = getattr(request.state, "perfient_user", None)
        if user:
            fwd_headers["X-Perfient-User"] = str(user)
        fwd_headers["X-Perfient-App-Id"] = app_id

        body = await request.body()
        try:
            async with httpx.AsyncClient(timeout=60.0, follow_redirects=False) as client:
                upstream = await client.request(
                    method=request.method,
                    url=target_url,
                    headers=fwd_headers,
                    content=body,
                )
        except (httpx.ConnectError, httpx.ReadError, httpx.ConnectTimeout) as exc:
            logger.debug("Container server for '%s' not ready yet (%s): %s", app_id, target_url, exc)
            return _render_progress_html(
                app_name,
                f"Starting {app_name}…",
                f"Container is running; waiting for app server on port {port} to accept connections.",
            )
        except Exception as exc:
            logger.warning("Upstream proxy error for app '%s' (%s): %s", app_id, target_url, exc)
            raise HTTPException(status_code=502, detail=f"App container unavailable: {exc}") from exc

        payload = upstream.content
        upstream_ctype = (upstream.headers.get("content-type") or "").lower()
        if "text/html" in upstream_ctype and payload:
            payload = _rewrite_html_root_paths(payload, app_id)

        out_resp = Response(content=payload, status_code=upstream.status_code)
        header_items = (
            upstream.headers.multi_items()
            if hasattr(upstream.headers, "multi_items")
            else upstream.headers.items()
        )
        for k, v in header_items:
            kl = k.lower()
            if kl in _HOP_BY_HOP_HEADERS:
                continue
            if kl == "location":
                out_resp.headers.append(k, _rewrite_location_header(v, app_id, request, target_host))
            else:
                out_resp.headers.append(k, v)
        return out_resp

    async def _proxy_referer_asset(prefix: str, subpath: str, request: Request):
        """Route root asset/chunk requests from proxied apps using same-origin Referer."""
        ref = request.headers.get("referer", "")
        ref_path = urlparse(ref).path if ref else ""
        m = _REFERER_APP_RE.match(ref_path)
        if not m:
            raise HTTPException(status_code=404, detail="Not found")
        app_id = m.group(1)

        from core.apps.security_gateway import _get_app_policy, check_user_app_access, resolve_session_user

        policy = _get_app_policy(app_id)
        if policy is None:
            raise HTTPException(status_code=404, detail="Not found")
        enabled, _tier, permissions = policy
        username = resolve_session_user(request)
        allowed, status_code, reason = check_user_app_access(username, app_id, permissions, enabled)
        if not allowed:
            raise HTTPException(status_code=status_code, detail=reason)
        request.state.perfient_user = username
        return await _proxy(app_id, f"{prefix}/{subpath}", request)

    @router.api_route("/_next/{subpath:path}", methods=["GET", "HEAD"])
    async def proxy_nextjs_referer_asset(subpath: str, request: Request):
        return await _proxy_referer_asset("_next", subpath, request)

    @router.api_route("/assets/{subpath:path}", methods=["GET", "HEAD"])
    async def proxy_rails_assets_referer_asset(subpath: str, request: Request):
        return await _proxy_referer_asset("assets", subpath, request)

    @router.api_route("/packs/{subpath:path}", methods=["GET", "HEAD"])
    async def proxy_packs_referer_asset(subpath: str, request: Request):
        return await _proxy_referer_asset("packs", subpath, request)

    @router.api_route("/static/{subpath:path}", methods=["GET", "HEAD"])
    async def proxy_static_referer_asset(subpath: str, request: Request):
        return await _proxy_referer_asset("static", subpath, request)

    @router.api_route("/public/{subpath:path}", methods=["GET", "HEAD"])
    async def proxy_public_referer_asset(subpath: str, request: Request):
        return await _proxy_referer_asset("public", subpath, request)

    @router.api_route("/apps/{app_id}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
    async def proxy_app_root(app_id: str, request: Request):
        return await _proxy(app_id, "", request)

    @router.api_route("/apps/{app_id}/{subpath:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
    async def proxy_app_subpath(app_id: str, subpath: str, request: Request):
        return await _proxy(app_id, subpath, request)

    return router
