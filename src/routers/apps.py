"""

App Hub Package Management Router for PerfientOS.

Supports package import, security hazard auditing, live component discovery, and lifecycle control.

"""

from __future__ import annotations

import logging

import os

import shutil

import tempfile

from pathlib import Path

from typing import Any



from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile

from fastapi.responses import FileResponse, RedirectResponse, Response, StreamingResponse
import io
import zipfile

from pydantic import BaseModel, Field



from core.apps.manager import app_manager

from core.apps.models import AppPackageInfo, SecurityScanReport

from core.apps.scanner import AppSecurityScanner



logger = logging.getLogger(__name__)



router = APIRouter(prefix="/api/apps", tags=["apps"])



def _sync_box_settings_app_state(app_id: str, state: bool | None):

    try:

        import server

        settings = server._load_box_settings()

        app_states = settings.get("app_states") or {}

        if state is None:

            app_states.pop(app_id, None)

        else:

            app_states[app_id] = state

        settings["app_states"] = app_states

        server._save_box_settings(settings)

    except Exception as exc:

        logger.warning("Could not sync app state in settings.json: %s", exc)







class ImportDirectoryRequest(BaseModel):

    path: str = Field(min_length=1, description="Absolute or relative path to app package directory")

    force: bool = Field(default=False, description="Force installation even if warnings exist")





@router.get("", response_model=list[AppPackageInfo])

def list_apps():

    """List all installed App Hub packages and their bundled capabilities."""

    return app_manager.list_apps()





@router.get("/packages")

def list_available_packages():

    """List uninstalled packages found in data/apps/packages/*.zip."""

    return app_manager.list_uninstalled_packages()


STARTER_TEMPLATE_FILES = {
    "perfient.yaml": """id: my-custom-app
name: My Custom App
version: 1.0.0
description: A modular AI-powered workspace application for PerfientOS.
author: Developer
category: Productivity
runtime: python:3.12
entrypoints:
  backend: backend/router.py:router
  frontend: frontend/index.html
icon: box
tags:
  - ai
  - productivity
builtin: false
""",
    "permissions.yaml": """storage:
  read:
    - data/my-custom-app
  write:
    - data/my-custom-app
models:
  chat:
    - default
    - perfient/*
  embeddings:
    - default
network:
  outbound: true
  allowed_hosts: []
tools: []
human_approval_required: []
""",
    "README.md": """# My Custom App for PerfientOS

## Overview
This application runs inside the PerfientOS modular App Hub.

## Directory Structure
- `perfient.yaml`: Manifest declaring app ID, entrypoints, and runtime.
- `permissions.yaml`: Security grants for storage, AI models, and network access.
- `backend/router.py`: FastAPI router mounted at `/api/my-custom-app`.
- `frontend/index.html`: Responsive web interface mounted at `/apps/my-custom-app/`.

## Launch & API
- Open the app directly from **App Hub** (`🚀 Open` -> `/apps/my-custom-app/`).
- Backend API routes are mounted at `/api/my-custom-app/...` and require an active PerfientOS user session.

## Packaging
From inside the project folder:
- Windows (PowerShell): `Compress-Archive -Path * -DestinationPath ..\\my-custom-app.zip -Force`
- Linux / macOS: `zip -r ../my-custom-app.zip .`
- Python: `python -m zipfile -c ../my-custom-app.zip *`
""",
    "backend/router.py": """\"\"\"
Backend router for My Custom App.
Mounted dynamically at /api/my-custom-app by PerfientOS.
\"\"\"
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from core.sdk import get_sdk

sdk = get_sdk("my-custom-app")
router = APIRouter(prefix="/api/my-custom-app", tags=["my-custom-app"])

class ChatRequest(BaseModel):
    message: str

@router.get("/status")
async def get_status(request: Request):
    user = sdk.auth.require_user(request)
    return {
        "status": "online",
        "app_id": sdk.app_id,
        "user": user,
        "storage": str(sdk.storage.get_app_dir()),
    }

@router.post("/chat")
async def chat_handler(req: ChatRequest, request: Request):
    user = sdk.auth.require_user(request)
    prompt = req.message.strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    try:
        reply = sdk.ai.complete(
            prompt=prompt,
            system_prompt="You are a helpful PerfientOS AI assistant.",
            temperature=0.4,
            user_id=user,
        )
        return {"reply": reply or "No response returned."}
    except Exception:
        chunks = []
        for chunk in sdk.ai.stream_router(prompt=prompt, user_id=user):
            if chunk.get("type") == "chunk":
                chunks.append(chunk.get("text", ""))
        return {"reply": "".join(chunks) or "AI service temporarily offline."}
""",
    "frontend/index.html": """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>My Custom App</title>
  <style>
    :root {
      --bg: #0f172a;
      --card: #1e293b;
      --border: #334155;
      --text: #f8fafc;
      --muted: #94a3b8;
      --accent: #0284c7;
      --accent-hover: #0369a1;
    }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      display: flex;
      flex-direction: column;
      align-items: center;
      padding: 40px 20px;
    }
    .container {
      max-width: 680px;
      width: 100%;
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 24px;
      box-shadow: 0 4px 20px rgba(0,0,0,0.3);
    }
    h1 { margin-top: 0; font-size: 22px; display: flex; align-items: center; gap: 10px; }
    p { color: var(--muted); font-size: 14px; line-height: 1.5; }
    textarea {
      width: 100%;
      box-sizing: border-box;
      background: #0f172a;
      border: 1px solid var(--border);
      border-radius: 8px;
      color: var(--text);
      padding: 12px;
      font-size: 14px;
      resize: vertical;
      min-height: 80px;
      margin-bottom: 12px;
    }
    button {
      background: var(--accent);
      color: white;
      border: none;
      padding: 10px 18px;
      border-radius: 8px;
      font-weight: 600;
      cursor: pointer;
      transition: background 0.2s;
    }
    button:hover { background: var(--accent-hover); }
    .response-box {
      margin-top: 16px;
      padding: 14px;
      background: #0f172a;
      border-radius: 8px;
      border: 1px solid var(--border);
      font-size: 13.5px;
      line-height: 1.6;
      white-space: pre-wrap;
      display: none;
    }
  </style>
</head>
<body>
  <div class="container">
    <div style="display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 6px;">
      <h1 style="margin: 0;">🚀 My Custom App</h1>
      <a href="/" style="color: var(--muted); font-size: 13px; text-decoration: none;">← PerfientOS</a>
    </div>
    <p>Powered by PerfientOS Developer SDK &amp; Local AI Runtime.</p>
    <textarea id="promptInput" placeholder="Ask local AI model something..."></textarea>
    <button id="sendBtn">Send Message</button>
    <div id="responseBox" class="response-box"></div>
  </div>
  <script>
    const sendBtn = document.getElementById('sendBtn');
    const promptInput = document.getElementById('promptInput');
    const responseBox = document.getElementById('responseBox');

    sendBtn.addEventListener('click', async () => {
      const msg = promptInput.value.trim();
      if (!msg) return;
      sendBtn.disabled = true;
      sendBtn.textContent = 'Processing...';
      responseBox.style.display = 'block';
      responseBox.textContent = 'Thinking...';
      try {
        const res = await fetch('/api/my-custom-app/chat', {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ message: msg })
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          throw new Error(res.status === 401
            ? 'Please sign in to PerfientOS to use this app.'
            : (data.detail || `Request failed (HTTP ${res.status})`));
        }
        responseBox.textContent = data.reply || JSON.stringify(data);
      } catch (err) {
        responseBox.textContent = 'Error: ' + err.message;
      } finally {
        sendBtn.disabled = false;
        sendBtn.textContent = 'Send Message';
      }
    });
  </script>
</body>
</html>
"""
}


@router.get("/template/files")
def get_template_files():
    """Retrieve raw file contents of the starter app template."""
    return {"files": STARTER_TEMPLATE_FILES}


@router.get("/template/download")
def download_starter_template():
    """Download starter app template as a zip archive."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for filename, content in STARTER_TEMPLATE_FILES.items():
            zf.writestr(filename, content)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="perfient-app-template.zip"'},
    )


def _find_doc_file(filename: str) -> Path | None:

    current = Path(__file__).resolve()

    candidates = [

        current.parent.parent / "docs" / filename,

        current.parent / "docs" / filename,

        Path("/app/docs") / filename,

        Path("/docs") / filename,

        current.parent.parent.parent / "docs" / filename,

        current.parent.parent / filename,

        Path("/host-root/home/perfientadmin/perfientos/docs") / filename,

        Path("/host-root/home/perfientadmin/perfientos/src/docs") / filename,

        Path("/host-root/opt/perfient/docs") / filename,

        Path("/host-root/opt/perfient/src/docs") / filename,

    ]

    for cand in candidates:

        if cand.is_file():

            return cand

        if cand.parent.is_dir():

            target_lower = filename.lower()

            try:

                for child in cand.parent.iterdir():

                    if child.is_file() and child.name.lower() == target_lower:

                        return child

            except Exception:

                pass



    host_home = Path("/host-root/home")

    if host_home.is_dir():

        try:

            for user_dir in host_home.iterdir():

                if user_dir.is_dir():

                    for sub in ["perfientos", "perfient", "perfient-stack"]:

                        doc_dir = user_dir / sub / "docs"

                        if (doc_dir / filename).is_file():

                            return doc_dir / filename

                        src_doc_dir = user_dir / sub / "src" / "docs"

                        if (src_doc_dir / filename).is_file():

                            return src_doc_dir / filename

        except Exception:

            pass



    return None





@router.get("/docs/knowledge-base")

def get_knowledge_base_doc(download: bool = False):
    """Retrieve or download the App Developer Knowledge Base & API Specification."""
    doc_path = _find_doc_file("CREATE_APP_KNOWLEDGE_BASE.md")
    content = ""
    if doc_path and doc_path.is_file():
        content = doc_path.read_text(encoding="utf-8")

    if not content or len(content) < 500:
        try:
            import sys
            repo_root = Path(__file__).resolve().parent.parent.parent
            if str(repo_root) not in sys.path:
                sys.path.insert(0, str(repo_root))
            from scripts.update_app_knowledge_base import generate_doc
            content = generate_doc()
        except Exception:
            pass

    if not content or len(content) < 500:
        try:
            import urllib.request
            req = urllib.request.Request("https://perfient.com/docs/CREATE_APP_KNOWLEDGE_BASE.md", headers={"User-Agent": "PerfientOS/1.0"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                if resp.status == 200:
                    fetched = resp.read().decode("utf-8")
                    if len(fetched) >= 500:
                        content = fetched
        except Exception:
            pass

    if not content:
        content = "# PerfientOS App Developer Knowledge Base\n\nDocument is generating..."

    if download:
        return Response(
            content=content,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="CREATE_APP_KNOWLEDGE_BASE.md"'},
        )
    return {"markdown": content}


@router.get("/docs/platform-api")
def get_platform_api_doc(download: bool = False):
    """Serve PerfientOS Platform API documentation (Model & File Access) for coding agents."""
    doc_path = Path(__file__).resolve().parent.parent.parent / "docs" / "PERFIENT_PLATFORM_API.md"
    if doc_path.is_file():
        content = doc_path.read_text(encoding="utf-8")
    else:
        content = "# PerfientOS Platform API\n\nDocumentation file is unavailable."

    if download:
        return Response(
            content=content,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="PERFIENT_PLATFORM_API.md"'},
        )
    return {"markdown": content}


@router.get("/os-folders")
def list_os_folders_for_app_policy(
    request: Request,
    path: str = Query(default="/"),
):
    """Browse OS directories starting from '/' when configuring App Security & Access Policy."""
    from core.apps.security_gateway import _has_registered_box_users
    from core.apps.storage_api import list_os_directory
    from routers.users import _require_admin_privileges

    if _has_registered_box_users():
        _require_admin_privileges(request)

    return list_os_directory(path)


@router.post("/packages/{app_id}/install")

@router.post("/{app_id}/install")

def install_app_package(app_id: str, force: bool = False):

    """Install an app from its package zip in data/apps/packages."""

    try:

        app = app_manager.install_package_by_id(app_id, force=force)

        _sync_box_settings_app_state(app_id, True)

        return {"ok": True, "app": app}

    except FileNotFoundError as fnf:

        raise HTTPException(status_code=404, detail=str(fnf))

    except PermissionError as perm_err:

        raise HTTPException(status_code=403, detail=str(perm_err))

    except Exception as exc:

        logger.exception("Error installing app package %s", app_id)

        raise HTTPException(status_code=400, detail=f"Install failed: {exc}")





@router.get("/packages/{app_id}/download")

def download_app_package(app_id: str):

    """Download package .zip archive from data/apps/packages."""

    target_zip = app_manager.packages_dir / f"{app_id}.zip"

    if not target_zip.is_file():

        found = None

        if app_manager.packages_dir.is_dir():

            for zfile in app_manager.packages_dir.glob("*.zip"):

                try:

                    import zipfile, yaml

                    with zipfile.ZipFile(zfile, "r") as zf:

                        for entry in zf.namelist():

                            if entry == "perfient.yaml" or entry.endswith("/perfient.yaml"):

                                mdata = yaml.safe_load(zf.read(entry)) or {}

                                if mdata.get("id") == app_id:

                                    found = zfile

                                    break

                except Exception:

                    pass

                if found:

                    break

        if not found:

            raise HTTPException(status_code=404, detail=f"Package zip for '{app_id}' not found.")

        target_zip = found



    return FileResponse(

        path=str(target_zip),

        filename=target_zip.name,

        media_type="application/zip",

    )





@router.get("/{app_id}", response_model=AppPackageInfo)

def get_app(app_id: str):

    """Get details, capabilities, and status for a specific app package."""

    app = app_manager.get_app(app_id)

    if not app:

        raise HTTPException(status_code=404, detail=f"App '{app_id}' not found.")

    return app





@router.get("/{app_id}/scan", response_model=SecurityScanReport)

def get_app_security_scan(app_id: str):

    """View the security audit report for an installed app."""

    app = app_manager.get_app(app_id)

    if not app:

        raise HTTPException(status_code=404, detail=f"App '{app_id}' not found.")

    return app.security_report





@router.post("/inspect")
async def inspect_app_package(
    file: UploadFile | None = File(None),
    path: str | None = Form(None),
):
    """
    Detect project archetype, trust tier, inferred permissions, and run pre-install
    security scanning on any app zip or directory without modifying disk or executing builds.
    """
    from core.apps.detector import detect_project
    from core.apps.github_import import safe_extract_zip

    if file and file.filename:
        with tempfile.TemporaryDirectory(prefix="perfient_inspect_") as tmpdir:
            tmp_dir_path = Path(tmpdir)
            filename = file.filename
            if not (filename.endswith(".zip") or filename.endswith(".perfient-app")):
                raise HTTPException(status_code=400, detail="Uploaded file must be a .zip or .perfient-app archive.")
            archive_path = tmp_dir_path / Path(filename).name
            archive_path.write_bytes(await file.read())
            fallback_label = Path(filename).stem

            extracted = tmp_dir_path / "extracted"
            try:
                safe_extract_zip(archive_path, extracted)
            except PermissionError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc

            subdirs = [p for p in extracted.iterdir() if p.is_dir() and p.name not in {"__MACOSX"}]
            target = subdirs[0] if len(subdirs) == 1 and not (extracted / "perfient.yaml").is_file() else extracted

            try:
                profile = detect_project(target, fallback_name=fallback_label)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            report = AppSecurityScanner.scan_package(target, allow_inferred_manifest=True)
            return {"ok": True, "profile": profile, "security_report": report}

    elif path:
        target_dir = Path(path).resolve()
        if not target_dir.is_dir():
            raise HTTPException(status_code=400, detail=f"Directory '{path}' not found.")
        try:
            profile = detect_project(target_dir, fallback_name=target_dir.name)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        report = AppSecurityScanner.scan_package(target_dir, allow_inferred_manifest=True)
        return {"ok": True, "profile": profile, "security_report": report}

    raise HTTPException(status_code=400, detail="Provide either a .zip file upload or directory path.")


@router.get("/{app_id}/policy")
def get_app_policy(app_id: str):
    """Return access control, network egress, CSP, and AI bridge security policy for an app."""
    app = app_manager.get_app(app_id)
    if not app:
        raise HTTPException(status_code=404, detail=f"App '{app_id}' not found.")

    available_users: list[str] = []
    try:
        from routers.users import _get_all_os_users
        import server

        with server._connect_auth_db() as conn:
            available_users = [r[0] for r in conn.execute("SELECT username FROM box_users ORDER BY username ASC").fetchall()]
        if not available_users:
            available_users = _get_all_os_users()
    except Exception:
        pass

    return {
        "ok": True,
        "app_id": app_id,
        "enabled": app.enabled,
        "trust_tier": app.manifest.trust_tier,
        "archetype": app.manifest.archetype,
        "auto_adapted": app.manifest.auto_adapted,
        "source_framework": app.manifest.source_framework,
        "permissions": app.permissions,
        "security_report": app.security_report,
        "available_users": available_users,
    }


@router.put("/{app_id}/policy")
def update_app_policy(app_id: str, policy: dict, request: Request):
    """Update zero-trust access control, network egress, and AI bridge policy for an installed app."""
    from core.apps.security_gateway import _has_registered_box_users
    from routers.users import _require_admin_privileges

    if _has_registered_box_users():
        _require_admin_privileges(request)

    before = app_manager.get_app(app_id)
    try:
        updated = app_manager.update_app_policy(app_id, policy)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    runtime_restarting = False
    if before and getattr(before.manifest, "trust_tier", "") == "isolated_container":
        bp = before.permissions
        container_changed = (
            list(bp.storage.read or []) != list(updated.storage.read or [])
            or list(bp.storage.write or []) != list(updated.storage.write or [])
            or bool(bp.network.outbound) != bool(updated.network.outbound)
            or str(bp.ai_bridge_mode or "none") != str(updated.ai_bridge_mode or "none")
        )
        if container_changed:
            app_manager.stop_app_runtime(app_id)
            app_manager.start_app_runtime(app_id, background=True)
            runtime_restarting = True

    return {
        "ok": True,
        "app_id": app_id,
        "permissions": updated,
        "runtime_restarting": runtime_restarting,
    }


@router.get("/{app_id}/secrets")
def get_app_secrets_endpoint(app_id: str):
    """Return masked per-app secret metadata (never exposes plaintext)."""
    from core.apps.secrets_store import get_app_secrets_masked

    app = app_manager.get_app(app_id)
    if not app:
        raise HTTPException(status_code=404, detail=f"App '{app_id}' not found.")
    detected = list(getattr(app.permissions, "env_vars_detected", []) or [])
    return {"ok": True, "app_id": app_id, "secrets": get_app_secrets_masked(app_id, detected_keys=detected)}


@router.put("/{app_id}/secrets")
def update_app_secrets_endpoint(app_id: str, payload: dict, request: Request):
    """Encrypt and store per-app environment secrets and restart container runtime if active."""
    from core.apps.secrets_store import get_app_secrets_masked, set_app_secrets
    from core.apps.security_gateway import _has_registered_box_users
    from routers.users import _require_admin_privileges

    if _has_registered_box_users():
        _require_admin_privileges(request)

    app = app_manager.get_app(app_id)
    if not app:
        raise HTTPException(status_code=404, detail=f"App '{app_id}' not found.")

    values = payload.get("secrets") if isinstance(payload.get("secrets"), dict) else payload
    if not isinstance(values, dict):
        raise HTTPException(status_code=400, detail="Provide a JSON object mapping secret keys to values.")

    updated_keys = set_app_secrets(app_id, values)
    if getattr(app.manifest, "trust_tier", "") == "isolated_container":
        app_manager.stop_app_runtime(app_id)
        app_manager.start_app_runtime(app_id)

    detected = list(getattr(app.permissions, "env_vars_detected", []) or [])
    return {
        "ok": True,
        "app_id": app_id,
        "updated_keys": updated_keys,
        "secrets": get_app_secrets_masked(app_id, detected_keys=detected),
    }


@router.get("/{app_id}/runtime")
def get_app_runtime_status(app_id: str):
    """Return runtime status for static or containerized apps."""
    from core.apps.container_runner import container_app_runner

    app = app_manager.get_app(app_id)
    if not app:
        raise HTTPException(status_code=404, detail=f"App '{app_id}' not found.")
    if getattr(app.manifest, "trust_tier", "") != "isolated_container":
        return {"ok": True, "app_id": app_id, "status": "static", "trust_tier": app.manifest.trust_tier}
    info = container_app_runner.get_runtime_status(app_id)
    return {"ok": True, "trust_tier": app.manifest.trust_tier, **info}


@router.post("/{app_id}/wake")
def wake_app_runtime(app_id: str, rebuild: bool = False):
    """Wake a sleeping containerized app on demand (or build/start it asynchronously)."""
    from core.apps.container_runner import container_app_runner

    app = app_manager.get_app(app_id)
    if not app:
        raise HTTPException(status_code=404, detail=f"App '{app_id}' not found.")

    info = container_app_runner.get_runtime_status(app_id)
    if rebuild or info.get("status") in {"not_created", "error", "crashed", "missing_env"}:
        app_manager.start_app_runtime(app_id, background=True)
        latest = container_app_runner.get_runtime_status(app_id)
        return {"ok": True, **latest}

    awake, port = container_app_runner.ensure_container_awake(app_id)
    latest = container_app_runner.get_runtime_status(app_id)
    return {"ok": awake, "status": "running" if awake else latest.get("status", "stopped"), "port": port, **latest}


@router.post("/{app_id}/sleep")
def sleep_app_runtime(app_id: str):
    """Put a containerized app to sleep (scale-to-zero)."""
    from core.apps.container_runner import container_app_runner

    app = app_manager.get_app(app_id)
    if not app:
        raise HTTPException(status_code=404, detail=f"App '{app_id}' not found.")
    stopped = container_app_runner.stop_container(app_id)
    return {"ok": stopped, "app_id": app_id, "status": "sleeping" if stopped else "stopped"}


@router.post("/import")

async def import_app_package(

    file: UploadFile | None = File(None),

    path: str | None = Form(None),

    force: bool = Form(False),

    name: str | None = Form(None),

    version: str | None = Form(None),

    description: str | None = Form(None),

    release_notes: str | None = Form(None),

    access_mode: str | None = Form(None),

    allowed_users: str | None = Form(None),

    require_auth: bool | None = Form(None),

    allow_outbound: bool | None = Form(None),

    allowed_hosts: str | None = Form(None),

    csp_connect_src: str | None = Form(None),

    ai_bridge_mode: str | None = Form(None),

):
    override_metadata = {
        "name": name,
        "version": version,
        "description": description,
        "release_notes": release_notes,
    }
    policy_overrides = {}
    if access_mode is not None:
        policy_overrides["access_mode"] = access_mode
    if allowed_users is not None:
        policy_overrides["allowed_users"] = allowed_users
    if require_auth is not None:
        policy_overrides["require_auth"] = require_auth
    if allow_outbound is not None:
        policy_overrides["allow_outbound"] = allow_outbound
    if allowed_hosts is not None:
        policy_overrides["allowed_hosts"] = allowed_hosts
    if csp_connect_src is not None:
        policy_overrides["csp_connect_src"] = csp_connect_src
    if ai_bridge_mode is not None:
        policy_overrides["ai_bridge_mode"] = ai_bridge_mode

    """

    Import an App Package into PerfientOS.

    Accepts either a .zip file upload or a local directory path.

    Performs security hazard scanning before installation.

    """

    if file and file.filename:

        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp_archive:

            tmp_path = Path(tmp_archive.name)

            try:

                filename = file.filename
                if not (filename.endswith(".zip") or filename.endswith(".perfient-app")):
                    raise HTTPException(status_code=400, detail="Uploaded file must be a .zip or .perfient-app archive.")
                content = await file.read()
                tmp_path.write_bytes(content)
                fallback_label = Path(filename).stem

                result = app_manager.import_package_from_zip(
                    tmp_path,
                    force=force,
                    override_metadata=override_metadata,
                    policy_overrides=policy_overrides or None,
                    fallback_name=fallback_label,
                )

                _sync_box_settings_app_state(result.manifest.id, True)

                return {"ok": True, "app": result}

            except HTTPException:

                raise

            except PermissionError as perm_err:

                raise HTTPException(status_code=403, detail=str(perm_err))

            except Exception as exc:

                logger.exception("Error importing uploaded app package")

                raise HTTPException(status_code=400, detail=f"Import failed: {exc}")

            finally:

                if tmp_path.exists():

                    tmp_path.unlink()



    elif path:

        target_dir = Path(path).resolve()

        if not target_dir.is_dir():

            raise HTTPException(status_code=400, detail=f"Directory '{path}' not found.")

        try:

            result = app_manager.import_package_from_directory(
                target_dir,
                force=force,
                override_metadata=override_metadata,
                policy_overrides=policy_overrides or None,
                fallback_name=target_dir.name,
            )

            _sync_box_settings_app_state(result.manifest.id, True)

            return {"ok": True, "app": result}

        except PermissionError as perm_err:

            raise HTTPException(status_code=403, detail=str(perm_err))

        except Exception as exc:

            logger.exception("Error importing app directory")

            raise HTTPException(status_code=400, detail=f"Import failed: {exc}")

    else:

        raise HTTPException(status_code=400, detail="Provide either a package .zip file upload or a local directory path.")





@router.post("/scan")

async def scan_package_preview(

    file: UploadFile | None = File(None),

    path: str | None = Form(None),

):

    """

    Preview security audit on an App Package without installing it.

    """

    if file and file.filename:

        with tempfile.TemporaryDirectory(prefix="perfient_scan_preview_") as tmpdir:

            tmp_dir_path = Path(tmpdir)

            archive_path = tmp_dir_path / file.filename

            content = await file.read()

            archive_path.write_bytes(content)



            extracted = tmp_dir_path / "extracted"
            from core.apps.github_import import safe_extract_zip

            try:
                safe_extract_zip(archive_path, extracted)
            except PermissionError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc

            subdirs = [p for p in extracted.iterdir() if p.is_dir() and p.name not in {"__MACOSX"}]

            target = subdirs[0] if len(subdirs) == 1 and not (extracted / "perfient.yaml").is_file() else extracted

            return AppSecurityScanner.scan_package(target)



    elif path:

        target_dir = Path(path).resolve()

        if not target_dir.is_dir():

            raise HTTPException(status_code=400, detail=f"Directory '{path}' not found.")

        return AppSecurityScanner.scan_package(target_dir)



    raise HTTPException(status_code=400, detail="Provide file upload or directory path to scan.")





@router.post("/{app_id}/enable")

def enable_app(app_id: str):

    """Enable an installed app package."""

    app = app_manager.get_app(app_id)

    if not app:

        raise HTTPException(status_code=404, detail=f"App '{app_id}' not found.")

    app_manager.enable_app(app_id)

    _sync_box_settings_app_state(app_id, True)

    return {"ok": True, "app_id": app_id, "enabled": True}





@router.post("/{app_id}/disable")

def disable_app(app_id: str):

    """Disable an installed app package and suspend its agents and workflows."""

    app = app_manager.get_app(app_id)

    if not app:

        raise HTTPException(status_code=404, detail=f"App '{app_id}' not found.")

    app_manager.disable_app(app_id)

    _sync_box_settings_app_state(app_id, False)

    return {"ok": True, "app_id": app_id, "enabled": False}





@router.delete("/packages/{app_id}")
def delete_app_package(app_id: str):
    """Permanently delete an app package archive (.zip) and uninstalled package entry."""
    pkg_zip = app_manager.packages_dir / f"{app_id}.zip"
    if pkg_zip.is_file():
        pkg_zip.unlink(missing_ok=True)
    target = app_manager.apps_dir / app_id
    if target.is_dir():
        app_manager.stop_app_runtime(app_id)
        shutil.rmtree(target, ignore_errors=True)
    with connect_chat_db() as conn:
        conn.execute("DELETE FROM installed_apps WHERE id = ?", (app_id,))
    app_manager.reload_platform_integrations()
    _sync_box_settings_app_state(app_id, None)
    return {"ok": True, "app_id": app_id, "deleted": True}


@router.delete("/{app_id}")

def uninstall_app(app_id: str):

    """Uninstall an app package and remove its assets."""

    app = app_manager.get_app(app_id)

    if not app:

        raise HTTPException(status_code=404, detail=f"App '{app_id}' not found.")

    app_manager.uninstall_app(app_id)

    _sync_box_settings_app_state(app_id, None)

    return {"ok": True, "app_id": app_id, "uninstalled": True}





@router.get("/{app_id}/export")

def export_app_package(app_id: str):

    """Export an app package as a downloadable .zip archive."""

    app = app_manager.get_app(app_id)

    if not app:

        raise HTTPException(status_code=404, detail=f"App '{app_id}' not found.")



    app_path = Path(app.path)

    if not app_path.is_dir():

        raise HTTPException(status_code=404, detail="App directory missing on disk.")



    tmp_zip = tempfile.mktemp(suffix=".zip")

    shutil.make_archive(tmp_zip.replace(".zip", ""), "zip", app_path)



    return FileResponse(

        path=tmp_zip,

        filename=f"{app_id}-{app.manifest.version}.zip",

        media_type="application/zip",

    )

