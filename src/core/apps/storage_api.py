"""
Scoped Storage & Filesystem Gateway for PerfientOS Apps.

Provides sandboxed, policy-enforced file access under:
  - Private per-app storage: <DATA_DIR>/app-data/<app_id>/
  - Explicitly granted shared folders: <DATA_DIR>/shared/<folder>/

Enforces user RBAC, storage.read / storage.write grants, path traversal and
symlink escape prevention, file size caps, and Watchdog audit logging.
"""
from __future__ import annotations

import base64
import logging
import os
import posixpath
import re
from pathlib import Path, PurePosixPath
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from core.apps.models import AppPermissions

logger = logging.getLogger(__name__)

_MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB per single REST read/write

app_storage_router = APIRouter(prefix="/api/apps/{app_id}/files", tags=["App Scoped Storage"])


def resolve_storage_root() -> Path:
    """Resolve PerfientOS data root hosting app-data/ and shared/."""
    override = os.environ.get("PERFIENT_STORAGE_ROOT", "").strip()
    if override:
        return Path(override).resolve()
    from core.apps.manager import app_manager

    return app_manager.apps_dir.resolve().parent


def resolve_shared_storage_root(data_root: Path | None = None) -> Path:
    """Resolve the Box shared files root (/data in PerfientBox containers, else <data_root>/shared)."""
    if data_root is not None:
        return (data_root / "shared").resolve()
    shared_override = os.environ.get("PERFIENT_SHARED_STORAGE_ROOT", "").strip()
    if shared_override:
        return Path(shared_override).resolve()
    storage_override = os.environ.get("PERFIENT_STORAGE_ROOT", "").strip()
    if storage_override:
        return (Path(storage_override).resolve() / "shared").resolve()

    if os.path.exists("/.dockerenv"):
        try:
            from core.apps.manager import app_manager
            from core.config import DATA_DIR

            data_path = Path(DATA_DIR)
            if data_path.is_dir() and app_manager.apps_dir.resolve().parent == Path("/opt/perfient/data"):
                return data_path.resolve()
        except Exception:
            pass

    return (resolve_storage_root() / "shared").resolve()


def resolve_os_root() -> Path:
    """Resolve host OS root for browsing & `scope='os'` storage access."""
    override = os.environ.get("PERFIENT_OS_BROWSE_ROOT", "").strip()
    if override:
        return Path(override).resolve()
    try:
        from core.config import HOST_ROOT

        if HOST_ROOT and os.path.exists(HOST_ROOT):
            return Path(HOST_ROOT).resolve()
    except Exception:
        pass
    return Path("/").resolve()


ALL_SHARED_GRANT = "*"
_FORBIDDEN_CONTAINER_TARGETS = {
    "/",
    "/etc",
    "/proc",
    "/sys",
    "/dev",
    "/bin",
    "/sbin",
    "/usr",
    "/lib",
    "/lib64",
    "/boot",
    "/root",
    "/var/run",
}


def _normalize_container_target(target_raw: str) -> str:
    target = str(target_raw or "").strip().replace("\\", "/")
    if not target.startswith("/") or "\x00" in target or ":" in target:
        return ""
    parts = [p for p in PurePosixPath(target).parts if p not in {"", ".", "/"}]
    if any(p == ".." for p in parts):
        return ""
    norm_target = "/" + "/".join(parts)
    if norm_target in _FORBIDDEN_CONTAINER_TARGETS or any(
        norm_target.startswith(f"{fb}/") for fb in _FORBIDDEN_CONTAINER_TARGETS if fb != "/"
    ):
        return ""
    return norm_target


def _normalize_grant_source(entry: str) -> str:
    raw = str(entry or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/app-data") or raw.startswith("app-data"):
        return ""
    if raw in {"/", "/shared", "/shared/", "shared", "shared/", "*", "/*", "/shared/*", "shared/*"}:
        return ALL_SHARED_GRANT
    if raw.startswith("/"):
        if not raw.startswith("/shared/"):
            return ""
        raw = raw[len("/shared/"):]
    elif raw.startswith("shared/"):
        raw = raw[len("shared/"):]
    raw = raw.strip("/")
    if not raw or raw in {".", ".."} or "/../" in f"/{raw}/" or "\x00" in raw or ":" in raw or "*" in raw:
        return ""
    return raw


def _normalize_os_grant_source(entry: str) -> str:
    raw = str(entry or "").strip().replace("\\", "/")
    if not raw.startswith("/") or re.match(r"^[A-Za-z]:(?:/|$)", raw):
        return ""
    if "\x00" in raw or ":" in raw or "*" in raw:
        return ""
    parts = [p for p in PurePosixPath(raw).parts if p not in {"", ".", "/"}]
    if any(p == ".." for p in parts):
        return ""
    norm = "/" + "/".join(parts)
    if norm == "/app-data" or norm.startswith("/app-data/") or norm == "/shared" or norm.startswith("/shared/"):
        return ""
    return norm


def parse_shared_folder_grant(entry: str) -> tuple[str, str | None]:
    """Parse a shared grant or `source:container_target` mapping into (source_grant, target_path).

    Returns ('', None) if invalid or targeting a protected container system directory.
    """
    raw = str(entry or "").strip().replace("\\", "/")
    if not raw or re.match(r"^[A-Za-z]:(?:/|$)", raw):
        return ("", None)
    if ":" in raw:
        lhs, rhs = raw.split(":", 1)
        src = _normalize_grant_source(lhs)
        norm_target = _normalize_container_target(rhs) if src else ""
        if not src or not norm_target:
            return ("", None)
        return (src, norm_target)
    return (_normalize_grant_source(raw), None)


def parse_os_folder_grant(entry: str) -> tuple[str, str | None]:
    """Parse an OS folder grant (starting from `/`) or `os_path:container_target` mapping.

    Excludes `/app-data*`, `/shared*`, wildcards, and forbidden container targets.
    """
    raw = str(entry or "").strip().replace("\\", "/")
    if not raw or re.match(r"^[A-Za-z]:(?:/|$)", raw):
        return ("", None)
    if ":" in raw:
        lhs, rhs = raw.split(":", 1)
        src = _normalize_os_grant_source(lhs)
        norm_target = _normalize_container_target(rhs) if src else ""
        if not src or not norm_target:
            return ("", None)
        return (src, norm_target)
    return (_normalize_os_grant_source(raw), None)


def normalize_shared_folder_grant(entry: str) -> str:
    """Normalize a shared folder grant such as '/shared/legal' -> 'legal', or '/' / '/shared' -> '*'.

    Returns empty string if entry refers to non-shared scope or is invalid.
    """
    return parse_shared_folder_grant(entry)[0]


def _audit_storage_violation(app_id: str, scope: str, rel_path: str, reason: str) -> None:
    try:
        from core.watchdog.audit.audit_logger import audit_logger
        from core.watchdog.schemas import SecuritySeverity

        audit_logger.log_policy_violation(
            agent_id=f"app:{app_id}",
            resource_or_tool=f"storage:{scope}:{rel_path}",
            reason=reason,
            violation_category="unauthorized_storage_access",
            severity=SecuritySeverity.HIGH,
        )
    except Exception:
        pass


def _audit_storage_action(app_id: str, username: str, action: str, scope: str, rel_path: str) -> None:
    try:
        from core.watchdog.schemas import EventCategory
        from core.watchdog.service import watchdog_service

        watchdog_service.audit.log(
            category=EventCategory.APP_LIFECYCLE,
            action_attempted=f"App '{app_id}' {action} ({scope}: {rel_path})",
            app_id=app_id,
            details={"user": username, "scope": scope, "path": rel_path},
        )
    except Exception:
        pass


def _authorize_storage_caller(app_id: str, request: Request) -> tuple[str, AppPermissions]:
    from core.apps.ai_bridge import verify_app_ai_token
    from core.apps.security_gateway import _get_app_policy, check_user_app_access, resolve_session_user

    auth = (request.headers.get("authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
        if token.startswith("pf_app_"):
            verified = verify_app_ai_token(token)
            if verified and verified[0] == app_id:
                return f"app:{app_id}", verified[1]

    policy = _get_app_policy(app_id)
    if policy is None:
        raise HTTPException(status_code=404, detail=f"App '{app_id}' not found")

    enabled, _tier, permissions = policy
    username = resolve_session_user(request)
    allowed, status_code, reason = check_user_app_access(username, app_id, permissions, enabled)
    if not allowed:
        raise HTTPException(status_code=status_code, detail=reason)
    return username or "user", permissions


def _normalize_rel_path(rel_path: str, *, allow_empty: bool = False) -> str:
    raw = str(rel_path or "").strip().replace("\\", "/")
    if "\x00" in raw or ":" in raw or raw.startswith("/"):
        raise HTTPException(status_code=403, detail="Absolute or malformed paths are forbidden.")
    parts = [p for p in PurePosixPath(raw).parts if p not in {"", "."}]
    if any(p == ".." for p in parts):
        raise HTTPException(status_code=403, detail="Path traversal ('..') is forbidden.")
    normalized = "/".join(parts)
    if not normalized and not allow_empty:
        raise HTTPException(status_code=400, detail="File path is required.")
    return normalized


def _resolve_confined_path(root: Path, rel_path: str) -> Path:
    root_resolved = root.resolve()
    target = root / rel_path if rel_path else root
    # Reject any pre-existing symlink escape along candidate ancestors
    probe = root
    if rel_path:
        for part in rel_path.split("/"):
            probe = probe / part
            if probe.is_symlink():
                try:
                    probe.resolve().relative_to(root_resolved)
                except ValueError as exc:
                    raise HTTPException(status_code=403, detail="Symlink escape outside sandbox is forbidden.") from exc
    resolved = target.resolve()
    try:
        resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Resolved path escapes app storage sandbox.") from exc
    return resolved


def _shared_grants_for_mode(perms: AppPermissions, *, write: bool) -> list[str]:
    grants: list[str] = []
    sources = list(perms.storage.write or []) if write else list(perms.storage.read or []) + list(perms.storage.write or [])
    for item in sources:
        norm = normalize_shared_folder_grant(item)
        if norm and norm not in grants:
            grants.append(norm)
    return grants


def _os_grants_for_mode(perms: AppPermissions, *, write: bool) -> list[str]:
    grants: list[str] = []
    sources = list(perms.storage.write or []) if write else list(perms.storage.read or []) + list(perms.storage.write or [])
    for item in sources:
        norm, _target = parse_os_folder_grant(item)
        if norm and norm not in grants:
            grants.append(norm)
    return grants


def _normalize_os_rel_path(rel_path: str, *, allow_empty: bool = False) -> str:
    raw = str(rel_path or "").strip().replace("\\", "/")
    if "\x00" in raw or ":" in raw or re.match(r"^[A-Za-z]:(?:/|$)", raw):
        raise HTTPException(status_code=403, detail="Malformed OS path is forbidden.")
    parts = [p for p in PurePosixPath(raw).parts if p not in {"", ".", "/"}]
    if any(p == ".." for p in parts):
        raise HTTPException(status_code=403, detail="Path traversal ('..') is forbidden.")
    normalized = "/" + "/".join(parts)
    if normalized == "/" and not allow_empty:
        raise HTTPException(status_code=400, detail="File path is required.")
    return normalized


def _resolve_os_confined_path(os_root: Path, norm_os_path: str, confine_root: Path | None = None) -> Path:
    """Resolve a POSIX OS path under os_root, remapping absolute symlinks and enforcing confinement."""
    os_root_res = os_root.resolve()
    bound_res = (confine_root or os_root_res).resolve()
    rel = norm_os_path.lstrip("/")
    rel_parts = [p for p in rel.split("/") if p]

    # When browsing host root ('/' mounted or native), walk segment-by-segment so
    # absolute symlinks under '/host-root' remap under '/host-root' rather than container '/'.
    is_host_prefix = os_root_res != Path(os_root_res.anchor)
    current = os_root_res
    seen_hops = 0
    queue = list(rel_parts)
    while queue:
        part = queue.pop(0)
        if part in {"", "."}:
            continue
        if part == "..":
            if current == os_root_res:
                raise HTTPException(status_code=403, detail="Resolved path escapes OS root.")
            current = current.parent
            continue
        candidate = current / part
        if candidate.is_symlink():
            seen_hops += 1
            if seen_hops > 40:
                raise HTTPException(status_code=403, detail="Symlink loop detected.")
            raw_link = os.readlink(candidate).replace("\\", "/")
            if is_host_prefix and raw_link.startswith("/"):
                link_norm = posixpath.normpath(raw_link)
                current = os_root_res
                queue = [p for p in link_norm.lstrip("/").split("/") if p] + queue
                continue
            resolved_sym = candidate.resolve()
            try:
                resolved_sym.relative_to(bound_res)
            except ValueError as exc:
                raise HTTPException(status_code=403, detail="Symlink escape outside sandbox is forbidden.") from exc
            current = resolved_sym
        else:
            current = candidate

    resolved = current.resolve()
    try:
        resolved.relative_to(bound_res)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Resolved path escapes allowed OS folder.") from exc
    return resolved


def list_os_directory(raw_path: str = "/") -> dict:
    """List OS directories and files starting from '/' (used by the Security & Access folder picker)."""
    norm_path = _normalize_os_rel_path(raw_path or "/", allow_empty=True)
    os_root = resolve_os_root()
    target = _resolve_os_confined_path(os_root, norm_path, confine_root=os_root)
    if not target.exists():
        raise HTTPException(status_code=404, detail=f"OS path '{norm_path}' not found.")
    if not target.is_dir():
        raise HTTPException(status_code=400, detail=f"OS path '{norm_path}' is not a directory.")

    parent: str | None = None
    if norm_path != "/":
        parent = str(PurePosixPath(norm_path).parent)

    entries: list[dict] = []
    try:
        children = list(target.iterdir())
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=f"Permission denied listing '{norm_path}'.") from exc
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"Unable to read directory '{norm_path}': {exc}") from exc

    is_host_prefix = os_root.resolve() != Path(os_root.resolve().anchor)
    for child in children:
        is_sym = False
        is_dir = False
        try:
            is_sym = child.is_symlink()
            if is_sym and is_host_prefix:
                raw_link = os.readlink(child).replace("\\", "/")
                if raw_link.startswith("/"):
                    remapped = _resolve_os_confined_path(
                        os_root,
                        posixpath.normpath(raw_link),
                        confine_root=os_root,
                    )
                    is_dir = remapped.is_dir()
                else:
                    is_dir = child.is_dir()
            else:
                is_dir = child.is_dir()
        except Exception:
            is_dir = False

        child_os_path = f"/{child.name}" if norm_path == "/" else f"{norm_path}/{child.name}"
        entries.append(
            {
                "name": child.name,
                "path": child_os_path,
                "is_dir": is_dir,
                "is_symlink": is_sym,
            }
        )

    entries.sort(key=lambda item: (not item["is_dir"], item["name"].lower()))
    return {"ok": True, "path": norm_path, "parent": parent, "entries": entries}


def _authorize_and_resolve_path(
    app_id: str,
    perms: AppPermissions,
    scope: str,
    rel_path: str,
    *,
    need_write: bool,
    allow_empty: bool = False,
) -> tuple[Path, str, Path]:
    base_root = resolve_storage_root()

    if scope == "private":
        norm_rel = _normalize_rel_path(rel_path, allow_empty=allow_empty)
        scope_root = (base_root / "app-data" / app_id).resolve()
        scope_root.mkdir(parents=True, exist_ok=True)
        target = _resolve_confined_path(scope_root, norm_rel)
        return scope_root, norm_rel, target

    if scope == "shared":
        norm_rel = _normalize_rel_path(rel_path, allow_empty=allow_empty)
        grants = _shared_grants_for_mode(perms, write=need_write)
        scope_root = resolve_shared_storage_root()
        if not norm_rel and allow_empty and not need_write:
            return scope_root, "", scope_root
        matched = (ALL_SHARED_GRANT in grants) or any(norm_rel == g or norm_rel.startswith(f"{g}/") for g in grants)
        if not matched:
            mode_label = "write" if need_write else "read"
            reason = f"Shared storage {mode_label} access denied for '{norm_rel or '/'}'."
            _audit_storage_violation(app_id, scope, norm_rel, reason)
            raise HTTPException(status_code=403, detail=reason)
        if need_write:
            scope_root.mkdir(parents=True, exist_ok=True)
        target = _resolve_confined_path(scope_root, norm_rel)
        return scope_root, norm_rel, target

    if scope == "os":
        norm_os = _normalize_os_rel_path(rel_path, allow_empty=allow_empty)
        grants = _os_grants_for_mode(perms, write=need_write)
        os_root = resolve_os_root()
        if norm_os == "/" and allow_empty and not need_write and "/" not in grants:
            return os_root, "/", os_root
        matching_grants = [
            g for g in grants if g == "/" or norm_os == g or norm_os.startswith(f"{g}/")
        ]
        if not matching_grants:
            mode_label = "write" if need_write else "read"
            reason = f"OS storage {mode_label} access denied for '{norm_os}'."
            _audit_storage_violation(app_id, scope, norm_os, reason)
            raise HTTPException(status_code=403, detail=reason)
        broadest = min(matching_grants, key=len)
        confine_root = (
            os_root
            if broadest == "/"
            else _resolve_os_confined_path(os_root, broadest, confine_root=os_root)
        )
        target = _resolve_os_confined_path(os_root, norm_os, confine_root=confine_root)
        return confine_root, norm_os, target

    raise HTTPException(status_code=400, detail=f"Unsupported storage scope '{scope}'.")


class WriteAppFileRequest(BaseModel):
    path: str = Field(..., min_length=1)
    content: str = ""
    scope: Literal["private", "shared", "os"] = "private"
    encoding: Literal["utf-8", "base64"] = "utf-8"


@app_storage_router.get("")
def list_app_files(
    app_id: str,
    request: Request,
    path: str = Query(default=""),
    scope: Literal["private", "shared", "os"] = Query(default="private"),
):
    """List files inside private app-data, granted shared folders, or granted OS folders."""
    _user, perms = _authorize_storage_caller(app_id, request)
    scope_root, norm_rel, target = _authorize_and_resolve_path(
        app_id, perms, scope, path, need_write=False, allow_empty=True
    )

    entries = []
    if scope == "shared" and not norm_rel:
        grants = _shared_grants_for_mode(perms, write=False)
        if ALL_SHARED_GRANT not in grants:
            for grant in sorted(grants):
                grant_dir = _resolve_confined_path(scope_root, grant)
                entries.append(
                    {
                        "name": grant,
                        "path": grant,
                        "is_dir": True,
                        "exists": grant_dir.exists(),
                        "size": 0,
                    }
                )
            return {"app_id": app_id, "scope": scope, "path": "", "entries": entries}

    if scope == "os" and norm_rel == "/":
        grants = _os_grants_for_mode(perms, write=False)
        if "/" not in grants:
            for grant in sorted(grants):
                try:
                    grant_dir = _resolve_os_confined_path(scope_root, grant, confine_root=scope_root)
                    exists = grant_dir.exists()
                except Exception:
                    exists = False
                entries.append(
                    {
                        "name": grant,
                        "path": grant,
                        "is_dir": True,
                        "exists": exists,
                        "size": 0,
                    }
                )
            return {"app_id": app_id, "scope": scope, "path": "/", "entries": entries}

    if not target.exists():
        return {"app_id": app_id, "scope": scope, "path": norm_rel, "entries": []}
    if not target.is_dir():
        raise HTTPException(status_code=400, detail=f"Path '{norm_rel}' is not a directory.")

    os_root = resolve_os_root() if scope == "os" else None
    for child in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        rel_child = (
            (f"/{child.name}" if norm_rel == "/" else f"{norm_rel}/{child.name}")
            if scope == "os"
            else (f"{norm_rel}/{child.name}" if norm_rel else child.name)
        )
        effective = child
        if child.is_symlink():
            if scope == "os" and os_root is not None:
                try:
                    effective = _resolve_os_confined_path(os_root, rel_child, confine_root=scope_root)
                except HTTPException:
                    continue
            else:
                try:
                    child.resolve().relative_to(scope_root)
                except ValueError:
                    continue
        try:
            stat = effective.stat()
            is_dir = effective.is_dir()
        except OSError:
            continue
        entries.append(
            {
                "name": child.name,
                "path": rel_child,
                "is_dir": is_dir,
                "size": 0 if is_dir else stat.st_size,
                "modified_at": int(stat.st_mtime),
            }
        )
    return {"app_id": app_id, "scope": scope, "path": norm_rel, "entries": entries}


@app_storage_router.get("/read")
def read_app_file(
    app_id: str,
    request: Request,
    path: str = Query(..., min_length=1),
    scope: Literal["private", "shared", "os"] = Query(default="private"),
    encoding: Literal["utf-8", "base64"] = Query(default="utf-8"),
):
    """Read a file from private app-data or an explicitly granted shared folder."""
    _user, perms = _authorize_storage_caller(app_id, request)
    _scope_root, norm_rel, target = _authorize_and_resolve_path(
        app_id, perms, scope, path, need_write=False, allow_empty=False
    )
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"File '{norm_rel}' not found.")

    size = target.stat().st_size
    if size > _MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail=f"File exceeds {_MAX_FILE_BYTES // (1024 * 1024)} MB limit.")

    raw = target.read_bytes()
    if encoding == "base64":
        content = base64.b64encode(raw).decode("ascii")
    else:
        content = raw.decode("utf-8", errors="replace")
    return {
        "app_id": app_id,
        "scope": scope,
        "path": norm_rel,
        "encoding": encoding,
        "size": size,
        "content": content,
    }


@app_storage_router.put("/write")
def write_app_file(app_id: str, body: WriteAppFileRequest, request: Request):
    """Write a file into private app-data or an explicitly granted writable shared folder."""
    username, perms = _authorize_storage_caller(app_id, request)
    scope_root, norm_rel, target = _authorize_and_resolve_path(
        app_id, perms, body.scope, body.path, need_write=True, allow_empty=False
    )

    if body.encoding == "base64":
        try:
            raw = base64.b64decode(body.content.encode("ascii"), validate=True)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid base64 payload.") from exc
    else:
        raw = body.content.encode("utf-8")

    if len(raw) > _MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail=f"Payload exceeds {_MAX_FILE_BYTES // (1024 * 1024)} MB limit.")

    target.parent.mkdir(parents=True, exist_ok=True)
    # Re-verify confined parent after mkdir
    if body.scope == "os":
        _resolve_os_confined_path(resolve_os_root(), norm_rel, confine_root=scope_root)
    else:
        _resolve_confined_path(scope_root, norm_rel)
    target.write_bytes(raw)
    _audit_storage_action(app_id, username, "write_file", body.scope, norm_rel)
    return {"ok": True, "app_id": app_id, "scope": body.scope, "path": norm_rel, "bytes": len(raw)}


@app_storage_router.delete("")
def delete_app_file(
    app_id: str,
    request: Request,
    path: str = Query(..., min_length=1),
    scope: Literal["private", "shared", "os"] = Query(default="private"),
):
    """Delete a file from private app-data or an explicitly granted writable shared folder."""
    username, perms = _authorize_storage_caller(app_id, request)
    _scope_root, norm_rel, target = _authorize_and_resolve_path(
        app_id, perms, scope, path, need_write=True, allow_empty=False
    )
    if not target.exists():
        raise HTTPException(status_code=404, detail=f"File '{norm_rel}' not found.")
    if target.is_dir():
        raise HTTPException(status_code=400, detail="Deleting directories is not supported via this endpoint.")

    target.unlink()
    _audit_storage_action(app_id, username, "delete_file", scope, norm_rel)
    return {"ok": True, "app_id": app_id, "scope": scope, "path": norm_rel}
