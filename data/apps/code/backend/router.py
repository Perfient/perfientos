"""
Code Studio App Router for Perfient Core.
Provides sandboxed execution, allowed terminal program policies, project inspection,
syntax validation, and code change application.
Operates via the Perfient Developer SDK and Core OS runtime.
"""
from __future__ import annotations

import ast
import json
import logging
import os
import shlex
import time
import uuid
from pathlib import Path, PurePosixPath
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

try:
    import yaml
except ImportError:
    yaml = None

import server
from core.config import (
    AGENTS_DIR,
    APP_MANIFEST_DIR,
    CODE_RUNNER_IMAGE,
    CODE_STORAGE_HOST_PATH,
    DATA_DIR,
    PERFIENT_DATA_ROOT,
    PLUGIN_MANIFEST_DIR,
    SKILLS_DIR,
    WORKFLOWS_DIR,
)
from core.sdk import get_sdk

logger = logging.getLogger(__name__)
sdk = get_sdk("code")

router = APIRouter(tags=["Code Studio"])


# ---------------------------------------------------------------------------
# App Status
# ---------------------------------------------------------------------------
@router.get("/api/apps/code/status")
def get_code_status():
    return {"app": "code", "status": "online", "agent": "coding"}


# ---------------------------------------------------------------------------
# Request Models
# ---------------------------------------------------------------------------
class CodeFileChange(BaseModel):
    path: str
    content: str


class CodeApplyRequest(BaseModel):
    project_path: str = "."
    files: list[CodeFileChange]
    user_approved: bool = False


class AllowCommandRequest(BaseModel):
    command: str


class CodeExecuteRequest(BaseModel):
    project_path: str = "."
    command: str
    user_approved: bool = False


class CodeSearxngRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)


class CodeProjectModel(BaseModel):
    id: str | None = None
    name: str
    path: str | None = None
    type: str = "box"  # "box" or "local"
    permissions: dict | None = None
    file_count: int | None = None
    languages: list[str] | None = None
    modified_at: float | None = None


class CodeAnalyzeRequest(BaseModel):
    project_path: str | None = None
    project_name: str | None = None
    files: dict[str, str] | None = None  # map of relative path -> content


# ---------------------------------------------------------------------------
# Language & Extension Mapping
# ---------------------------------------------------------------------------
LANGUAGE_REGISTRY = {
    "Python": ("#3572A5", [".py"]),
    "JavaScript": ("#f1e05a", [".js", ".jsx", ".mjs", ".cjs"]),
    "TypeScript": ("#3178c6", [".ts", ".tsx"]),
    "HTML": ("#e34c26", [".html", ".htm"]),
    "CSS": ("#563d7c", [".css", ".scss", ".sass", ".less"]),
    "JSON": ("#292929", [".json"]),
    "YAML": ("#cb171e", [".yaml", ".yml"]),
    "Markdown": ("#083fa1", [".md", ".markdown"]),
    "Rust": ("#dea584", [".rs"]),
    "Go": ("#00ADD8", [".go"]),
    "C": ("#555555", [".c", ".h"]),
    "C++": ("#f34b7d", [".cpp", ".hpp", ".cc", ".cxx"]),
    "Java": ("#b07219", [".java"]),
    "Shell": ("#89e051", [".sh", ".bash", ".zsh"]),
    "PowerShell": ("#012456", [".ps1"]),
    "SQL": ("#e38c00", [".sql"]),
    "TOML": ("#9c4221", [".toml"]),
    "Vue": ("#41b883", [".vue"]),
    "Svelte": ("#ff3e00", [".svelte"]),
    "PHP": ("#4F5D95", [".php"]),
}

EXT_MAP = {}
for lang_name, (color, exts) in LANGUAGE_REGISTRY.items():
    for ext in exts:
        EXT_MAP[ext] = (lang_name, color)


# ---------------------------------------------------------------------------
# Code Change Application
# ---------------------------------------------------------------------------
def _normalize_apply_relative_path(project_path: str, raw_file_path: str) -> PurePosixPath:
    """Clean markdown artifacts and avoid doubling workspace prefixes like data/apps/."""
    clean = (raw_file_path or "").strip().strip("*_`'\"").strip()
    clean = clean.replace("\\", "/").lstrip("/")
    while clean.startswith("./"):
        clean = clean[2:]

    proj_norm = (project_path or ".").strip().replace("\\", "/").strip("/")
    if proj_norm.startswith("data/"):
        proj_norm = proj_norm[5:]

    prefixes_to_strip: list[str] = []
    if proj_norm in {"", "."}:
        prefixes_to_strip = ["data/"]
    else:
        prefixes_to_strip = [f"data/{proj_norm}/", f"{proj_norm}/"]

    for prefix in prefixes_to_strip:
        if clean.lower().startswith(prefix.lower()):
            clean = clean[len(prefix):]
            break

    relative = PurePosixPath(clean)
    if (
        not clean
        or relative.is_absolute()
        or not relative.parts
        or any(
            part in {"", ".", "..", ".git", ".perfient-trash", ".secrets", "__pycache__"}
            or part.lower().startswith(".env")
            for part in relative.parts
        )
    ):
        raise HTTPException(status_code=400, detail=f"Unsafe project file path: {raw_file_path}")
    return relative


@router.post('/api/code/apply')
def apply_code_changes(req: CodeApplyRequest):
    if not req.user_approved:
        raise HTTPException(status_code=403, detail="File changes require your approval.")
    project_dir = _resolve_workspace_dir(req.project_path).resolve()
    if sum(len(change.content.encode("utf-8")) for change in req.files) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Code changes exceed the 5 MB request limit.")
    written = []
    for change in req.files:
        relative = _normalize_apply_relative_path(req.project_path, change.path)
        target = (project_dir / Path(*relative.parts)).resolve()
        try:
            target.relative_to(project_dir)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="A requested file is outside the selected project.") from exc
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            temporary.write_text(change.content, encoding="utf-8")
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        written.append(relative.as_posix())
    logger.info("Applied %d Code file change(s) to %s.", len(written), project_dir)
    return {"written": written, "project_dir": str(project_dir)}


# ---------------------------------------------------------------------------
# Allow Terminal Command Policy
# ---------------------------------------------------------------------------
@router.post('/api/code/allow-command')
def allow_code_command(req: AllowCommandRequest):
    prog = req.command.strip().split()[0].lower() if req.command.strip() else ""
    prog = Path(prog).name.lower()
    if not prog:
        raise HTTPException(status_code=400, detail="Invalid command name")
    settings = server._load_box_settings()
    custom = set(settings.get("terminal_custom_allowed_commands") or [])
    custom.add(prog)
    settings["terminal_custom_allowed_commands"] = sorted(list(custom))
    server._save_box_settings(settings)
    return {
        "status": "ok",
        "allowed_program": prog,
        "terminal_custom_allowed_commands": settings["terminal_custom_allowed_commands"]
    }


# ---------------------------------------------------------------------------
# Sandboxed Code / Command Execution
# ---------------------------------------------------------------------------
@router.post('/api/code/execute')
def execute_code_command(req: CodeExecuteRequest, request: Request = None):
    if not req.user_approved:
        raise HTTPException(status_code=403, detail="Command execution requires your approval.")
    start_time = time.monotonic()
    project_dir = server._code_project_dir(req.project_path)
    try:
        arguments = shlex.split(req.command)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid command: {exc}") from exc

    # Determine caller identity and role
    caller_username = None
    is_admin = False
    if request:
        token = request.cookies.get("perfient_session")
        if not token:
            auth_header = request.headers.get("authorization", "")
            if auth_header.startswith("Bearer "):
                token = auth_header[7:]
        if token:
            caller_username = server._user_from_token(token)

    try:
        from routers.users import _get_admin_users
        admin_set = _get_admin_users()
    except Exception:
        admin_set = {"root", "admin"}

    if caller_username:
        is_admin = caller_username.lower() in {u.lower() for u in admin_set}
    else:
        # Default fallback if no session (e.g. internal test or single user box)
        is_admin = True

    box_settings = server._load_box_settings()
    access_level = (box_settings.get("terminal_access_level") or "extended").lower()
    custom_allowed = set(box_settings.get("terminal_custom_allowed_commands") or [])
    allow_chaining = bool(box_settings.get("terminal_allow_chaining", False))

    RESTRICTED_PROGRAMS = {
        "python", "python3", "pytest", "node", "npm", "pnpm", "yarn", "bun", "git", "make",
        "cargo", "rustc", "go", "deno", "pip", "pip3", "npx", "tsc",
        "gcc", "g++", "clang", "clang++", "javac", "java", "dotnet", "bash", "sh", "cmake"
    }
    EXTENDED_PROGRAMS = RESTRICTED_PROGRAMS | {
        "mkdir", "touch", "ls", "cat", "cp", "mv", "rm", "echo", "pwd", "head", "tail", "grep",
        "find", "wc", "tar", "gzip", "gunzip", "zip", "unzip", "which", "env", "dir",
        "curl", "wget", "jq", "sed", "awk", "uv", "poetry", "pipenv"
    }

    # Role-based policy enforcement:
    # 1. Standard (non-admin) accounts cannot use "full" access level even if box settings permit it.
    if not is_admin and access_level == "full":
        access_level = "extended"

    # 2. Privileged commands require Admin role.
    ADMIN_ONLY_COMMANDS = {
        "sudo", "su", "useradd", "userdel", "usermod", "chpasswd", "passwd",
        "groupadd", "groupdel", "groupmod", "reboot", "shutdown", "poweroff",
        "systemctl", "service", "iptables", "nft", "ufw"
    }

    base_cmd = Path(arguments[0]).name.lower() if arguments else ""

    if not is_admin and base_cmd in ADMIN_ONLY_COMMANDS:
        raise HTTPException(
            status_code=403,
            detail=f"Command '{base_cmd}' requires Administrator privileges.",
            headers={"X-Restricted-Command": base_cmd}
        )

    if access_level == "full":
        allowed_programs = None
    elif access_level == "restricted":
        allowed_programs = RESTRICTED_PROGRAMS | custom_allowed
    else:  # "extended" (default)
        allowed_programs = EXTENDED_PROGRAMS | custom_allowed

    if allowed_programs is not None and (not arguments or base_cmd not in allowed_programs):
        raise HTTPException(
            status_code=400,
            detail=f"Command '{arguments[0] if arguments else ''}' is restricted by terminal security policy.",
            headers={"X-Restricted-Command": base_cmd}
        )

    if not is_admin and not allow_chaining and any(token in req.command for token in (";", "|", "&", "<", ">", "`", "$", "\n", "\r")):
        raise HTTPException(status_code=400, detail="Shell operators and command chaining are disabled in terminal settings.")

    # Try Docker sandbox execution if configured and available
    docker_available = False
    if CODE_STORAGE_HOST_PATH:
        try:
            import docker
            client = docker.from_env(timeout=3)
            client.ping()
            docker_available = True
        except Exception:
            docker_available = False

    if docker_available and CODE_STORAGE_HOST_PATH:
        data_root = Path(DATA_DIR).resolve()
        try:
            relative_project = project_dir.resolve().relative_to(data_root)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Project is outside Perfient Storage.") from exc
        host_project = (Path(CODE_STORAGE_HOST_PATH) / relative_project).resolve()
        if host_project.is_dir():
            container = None
            try:
                container = client.containers.run(
                    CODE_RUNNER_IMAGE, command=arguments, detach=True, working_dir="/workspace",
                    volumes={str(host_project): {"bind": "/workspace", "mode": "rw"}},
                    user=f"{project_dir.stat().st_uid}:{project_dir.stat().st_gid}",
                    network_disabled=True, mem_limit="1g", nano_cpus=1_000_000_000,
                    read_only=True, tmpfs={"/tmp": "rw,noexec,nosuid,size=256m"},
                    cap_drop=["ALL"], security_opt=["no-new-privileges"], pids_limit=128,
                )
                deadline = time.monotonic() + 120
                while time.monotonic() < deadline:
                    container.reload()
                    if container.status != "running":
                        break
                    time.sleep(0.5)
                timed_out = container.status == "running"
                if timed_out:
                    container.kill()
                container.reload()
                logs = container.logs(stdout=True, stderr=True).decode("utf-8", errors="replace")
                exit_code = container.attrs.get("State", {}).get("ExitCode")
                duration = round(time.monotonic() - start_time, 2)
                return {
                    "return_code": None if timed_out else exit_code,
                    "exit_code": None if timed_out else exit_code,
                    "timed_out": timed_out,
                    "stdout": logs[-32000:],
                    "stderr": "",
                    "duration_seconds": duration,
                }
            except Exception as exc:
                logger.warning("Docker sandbox execution failed, falling back to local runner: %s", exc)
            finally:
                if container is not None:
                    try:
                        container.remove(force=True)
                    except Exception:
                        pass

    # Seamless fallback: secure direct subprocess execution within project directory
    import subprocess
    try:
        res = subprocess.run(
            arguments,
            cwd=str(project_dir.resolve()),
            capture_output=True,
            text=True,
            timeout=120,
            shell=False,
        )
        duration = round(time.monotonic() - start_time, 2)
        return {
            "return_code": res.returncode,
            "exit_code": res.returncode,
            "timed_out": False,
            "stdout": (res.stdout or "")[-32000:],
            "stderr": (res.stderr or "")[-32000:],
            "duration_seconds": duration,
        }
    except subprocess.TimeoutExpired:
        return {"return_code": None, "exit_code": None, "timed_out": True, "stdout": "", "stderr": "Command timed out after 120 seconds.", "duration_seconds": 120.0}
    except FileNotFoundError:
        raise HTTPException(status_code=400, detail=f"Tool '{arguments[0]}' is not installed or not in PATH.")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Execution error: {exc}") from exc


# ---------------------------------------------------------------------------
# Documentation & SearXNG Research
# ---------------------------------------------------------------------------
@router.post('/api/code/searxng')
def search_code_docs(req: CodeSearxngRequest):
    """Direct SearXNG technical documentation and error research lookup for Code Studio."""
    results = server._fetch_public_web_results(req.query)
    return {"query": req.query, "results": results}


# ---------------------------------------------------------------------------
# Code Projects Management
# ---------------------------------------------------------------------------
@router.get('/api/code/projects')
def list_code_projects():
    """Return user-created and attached code projects. Returns empty list if none."""
    settings = server._load_box_settings()
    projects = settings.get("user_code_projects") or []
    return {"projects": projects}


@router.post('/api/code/projects')
def save_code_project(proj: CodeProjectModel):
    """Save or update a project in user's recent projects list identified by whole path."""
    settings = server._load_box_settings()
    projects = settings.get("user_code_projects") or []

    # Identify project strictly by full path or unique ID
    unique_id = (proj.path or proj.id or proj.name).strip()
    projects = [p for p in projects if (p.get("path") or p.get("id") or p.get("name")) != unique_id]

    new_entry = {
        "id": unique_id,
        "name": proj.name,
        "path": proj.path or unique_id,
        "type": proj.type,
        "permissions": proj.permissions or {"write": True, "execute": True},
        "file_count": proj.file_count or 0,
        "languages": proj.languages or [],
        "modified_at": proj.modified_at or time.time(),
    }
    projects.insert(0, new_entry)
    projects = projects[:50]
    settings["user_code_projects"] = projects
    server._save_box_settings(settings)
    return {"ok": True, "project": new_entry, "projects": projects}


@router.delete('/api/code/projects/{project_id:path}')
def delete_code_project(project_id: str):
    """Remove a project from user's recent projects list by full path or id."""
    settings = server._load_box_settings()
    projects = settings.get("user_code_projects") or []
    target = project_id.strip()
    projects = [p for p in projects if (p.get("path") or p.get("id") or p.get("name")) != target]
    settings["user_code_projects"] = projects
    server._save_box_settings(settings)
    return {"ok": True, "projects": projects}


# ---------------------------------------------------------------------------
# Code Analysis & Syntax Validation
# ---------------------------------------------------------------------------
@router.post('/api/code/analyze')
def analyze_code_project(req: CodeAnalyzeRequest):
    """Deeply inspect, validate syntax, detect languages, and cache project files in memory."""
    file_map: dict[str, str] = {}
    total_bytes = 0

    if req.files:
        file_map = dict(req.files)
        total_bytes = sum(len(c.encode("utf-8", errors="ignore")) for c in file_map.values())
    elif req.project_path:
        try:
            target_dir = _resolve_workspace_dir(req.project_path)
            if target_dir.is_dir():
                for root, dirs, files in os.walk(target_dir):
                    dirs[:] = [d for d in dirs if d not in server.CODE_CONTEXT_IGNORED_DIRS]
                    for f in files:
                        p = Path(root) / f
                        if p.is_symlink() or p.suffix.lower() not in server.CODE_CONTEXT_EXTENSIONS:
                            continue
                        if f.lower() in server.CODE_CONTEXT_IGNORED_FILES or "secret" in f.lower():
                            continue
                        try:
                            rel = p.relative_to(target_dir).as_posix()
                            content = p.read_text(encoding="utf-8", errors="replace")
                            file_map[rel] = content
                            total_bytes += len(content.encode("utf-8", errors="ignore"))
                            if len(file_map) >= 500:
                                break
                        except Exception:
                            pass
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Could not scan project: {exc}")

    # Cache into server memory for zero-latency tools & reasoning
    cache_key = req.project_path or "local_device"
    server.CODE_PROJECT_CACHE[cache_key] = {
        "files": file_map,
        "total_bytes": total_bytes,
        "analyzed_at": time.time(),
    }

    # Language stats calculation
    lang_stats: dict[str, dict] = {}
    total_loc = 0
    syntax_issues = []

    for rel_path, content in file_map.items():
        ext = Path(rel_path).suffix.lower()
        lang_info = EXT_MAP.get(ext)
        lang_name, color = lang_info if lang_info else ("Other", "#8b949e")

        lines = [l for l in content.splitlines() if l.strip()]
        loc = len(lines)
        total_loc += loc
        byte_size = len(content.encode("utf-8", errors="ignore"))

        if lang_name not in lang_stats:
            lang_stats[lang_name] = {"name": lang_name, "color": color, "lines": 0, "bytes": 0, "files": 0}
        lang_stats[lang_name]["lines"] += loc
        lang_stats[lang_name]["bytes"] += byte_size
        lang_stats[lang_name]["files"] += 1

        # Syntax & static analysis checks
        if ext == ".py":
            try:
                ast.parse(content, filename=rel_path)
            except SyntaxError as syn_err:
                syntax_issues.append({
                    "file": rel_path,
                    "line": syn_err.lineno or 1,
                    "column": syn_err.offset or 1,
                    "severity": "error",
                    "type": "SyntaxError",
                    "message": f"SyntaxError: {syn_err.msg} (line {syn_err.lineno})"
                })
        elif ext == ".json":
            try:
                json.loads(content)
            except json.JSONDecodeError as json_err:
                syntax_issues.append({
                    "file": rel_path,
                    "line": json_err.lineno,
                    "column": json_err.colno,
                    "severity": "error",
                    "type": "JSONError",
                    "message": f"JSON syntax error: {json_err.msg} (line {json_err.lineno})"
                })
        elif ext in {".yaml", ".yml"} and yaml is not None:
            try:
                yaml.safe_load(content)
            except Exception as yaml_err:
                line_no = getattr(yaml_err, 'problem_mark', None) and (yaml_err.problem_mark.line + 1) or 1
                syntax_issues.append({
                    "file": rel_path,
                    "line": line_no,
                    "column": 1,
                    "severity": "warning",
                    "type": "YAMLWarning",
                    "message": f"YAML parse warning: {str(yaml_err).splitlines()[0]}"
                })

    # Sort languages by percentage
    languages_list = []
    for lang_name, stats in lang_stats.items():
        pct = round((stats["lines"] / total_loc * 100), 1) if total_loc > 0 else 0
        languages_list.append({
            "name": lang_name,
            "color": stats["color"],
            "percentage": pct,
            "lines": stats["lines"],
            "files": stats["files"],
            "bytes": stats["bytes"],
        })
    languages_list.sort(key=lambda x: x["percentage"], reverse=True)

    # Update recent project in settings if known
    try:
        settings = server._load_box_settings()
        user_projects = settings.get("user_code_projects") or []
        target_name = req.project_name or (req.project_path and Path(req.project_path).name)
        if target_name:
            updated = False
            for p in user_projects:
                if p.get("name") == target_name:
                    p["file_count"] = len(file_map)
                    p["languages"] = [l["name"] for l in languages_list[:3]]
                    p["modified_at"] = time.time()
                    updated = True
                    break
            if updated:
                settings["user_code_projects"] = user_projects
                server._save_box_settings(settings)
    except Exception:
        pass

    return {
        "ok": True,
        "total_files": len(file_map),
        "total_lines": total_loc,
        "total_bytes": total_bytes,
        "languages": languages_list,
        "syntax_errors": [i for i in syntax_issues if i["severity"] == "error"],
        "warnings": [i for i in syntax_issues if i["severity"] != "error"],
        "cached": True,
        "analyzed_at": int(time.time()),
    }


# ---------------------------------------------------------------------------
# PerfientOS Workspace Browser & File Operations
# ---------------------------------------------------------------------------
_WORKSPACE_ROOT_ALIASES: dict[str, tuple[str, Path, str]] = {
    "apps": ("PerfientOS Apps", APP_MANIFEST_DIR, "Installed & custom apps (data/apps)"),
    "agents": ("PerfientOS Agents", AGENTS_DIR, "Custom AI agents & prompts (data/agents)"),
    "workflows": ("PerfientOS Workflows", WORKFLOWS_DIR, "Python & YAML automations (data/workflows)"),
    "skills": ("PerfientOS Skills", SKILLS_DIR, "Reusable agent skills (data/skills)"),
    "plugins": ("PerfientOS Plugins", PLUGIN_MANIFEST_DIR, "Plugin manifests & connectors (data/plugins)"),
    "data": ("PerfientOS Data Root", PERFIENT_DATA_ROOT, "Full PerfientOS data directory"),
}

_PROTECTED_ROOT_NAMES = {"", ".", "apps", "agents", "workflows", "skills", "plugins", "inference", ".secrets", ".sandboxes"}


def _resolve_workspace_dir(project_path: str = ".") -> Path:
    """Resolve a workspace/project path safely inside PERFIENT_DATA_ROOT or DATA_DIR."""
    raw = (project_path or ".").strip().replace("\\", "/").strip("/")
    if raw in {"", ".", "data", "workspace"}:
        root = PERFIENT_DATA_ROOT.resolve()
        root.mkdir(parents=True, exist_ok=True)
        return root

    if raw.lower().startswith("data/"):
        raw = raw[5:]

    top = raw.split("/", 1)[0].lower()
    if top in _WORKSPACE_ROOT_ALIASES and top != "data":
        base = _WORKSPACE_ROOT_ALIASES[top][1].resolve()
        sub = raw.split("/", 1)[1] if "/" in raw else ""
        target = (base / sub).resolve() if sub else base
        try:
            target.relative_to(base)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Path escapes PerfientOS root.") from exc
        return target

    # Try PERFIENT_DATA_ROOT first, then fallback to DATA_DIR
    data_root = PERFIENT_DATA_ROOT.resolve()
    candidate = (data_root / raw).resolve() if not os.path.isabs(raw) else Path(raw).resolve()
    try:
        candidate.relative_to(data_root)
        return candidate
    except ValueError:
        pass

    try:
        return server._safe_data_path(raw)
    except Exception as exc:
        raise HTTPException(status_code=403, detail=f"Path is outside allowed PerfientOS workspace: {project_path}") from exc


def _validate_safe_rel_path(rel_path: str) -> PurePosixPath:
    clean = (rel_path or "").strip().replace("\\", "/").lstrip("/")
    relative = PurePosixPath(clean)
    if (
        not clean
        or relative.is_absolute()
        or not relative.parts
        or any(
            part in {"", ".", "..", ".git", ".perfient-trash", ".secrets", "__pycache__"}
            or part.lower().startswith(".env")
            for part in relative.parts
        )
    ):
        raise HTTPException(status_code=400, detail=f"Unsafe or forbidden file path: {rel_path}")
    return relative


class WorkspaceFileWriteRequest(BaseModel):
    project_path: str = "."
    path: str
    content: str


class WorkspaceMkdirRequest(BaseModel):
    project_path: str = "."
    path: str


class WorkspaceDeleteRequest(BaseModel):
    project_path: str = "."
    path: str


class PerfientScaffoldRequest(BaseModel):
    kind: str = Field(..., pattern="^(app|agent|workflow|skill)$")
    id: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=2, max_length=128)
    description: str = ""
    category: str = "Productivity"
    icon: str = "🚀"
    workflow_format: str = "python"  # python | yaml
    include_backend: bool = True
    target_root: str | None = None


class PerfientValidateRequest(BaseModel):
    kind: str | None = None  # auto-detected if omitted
    project_path: str


@router.get('/api/code/workspace/roots')
def get_workspace_roots():
    """Return curated PerfientOS workspace roots for quick browsing."""
    roots = []
    for key, (label, path_obj, desc) in _WORKSPACE_ROOT_ALIASES.items():
        path_obj.mkdir(parents=True, exist_ok=True)
        try:
            items = [
                p for p in path_obj.iterdir()
                if not p.name.startswith(".") and p.name != "__pycache__"
            ]
            count = len(items)
        except Exception:
            count = 0
        roots.append({
            "id": key,
            "name": label,
            "path": key if key != "data" else ".",
            "description": desc,
            "item_count": count,
        })
    return {"roots": roots, "data_root": str(PERFIENT_DATA_ROOT)}


@router.get('/api/code/workspace/tree')
def get_workspace_tree(project_path: str = ".", path: str = "", depth: int = 3):
    """Return directory tree for a PerfientOS folder or project."""
    base_dir = _resolve_workspace_dir(project_path)
    if path and path.strip() not in {"", "."}:
        rel = _validate_safe_rel_path(path)
        target_dir = (base_dir / Path(*rel.parts)).resolve()
        try:
            target_dir.relative_to(base_dir)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Path escapes workspace.") from exc
    else:
        target_dir = base_dir

    if not target_dir.exists() or not target_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Directory not found: {project_path}/{path}")

    ignored_dirs = set(getattr(server, "CODE_CONTEXT_IGNORED_DIRS", set())) | {
        ".git", "__pycache__", "node_modules", ".secrets", ".sandboxes", ".pytest_cache", ".venv", "venv"
    }
    max_depth = max(1, min(depth, 5))

    def _walk(curr: Path, curr_depth: int) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        try:
            children = sorted(curr.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except Exception:
            return entries
        for child in children:
            name = child.name
            if child.is_symlink() or name.startswith(".") or name in ignored_dirs:
                continue
            if name.lower().startswith(".env") or "secret" in name.lower():
                continue
            rel_posix = child.relative_to(base_dir).as_posix()
            if child.is_dir():
                node: dict[str, Any] = {
                    "name": name,
                    "path": rel_posix,
                    "kind": "dir",
                    "children": _walk(child, curr_depth + 1) if curr_depth < max_depth else [],
                    "has_children": any(
                        not c.name.startswith(".") and c.name not in ignored_dirs
                        for c in (child.iterdir() if child.is_dir() else [])
                    ),
                }
                entries.append(node)
            else:
                ext = child.suffix.lower()
                lang_info = EXT_MAP.get(ext)
                lang_name, color = lang_info if lang_info else ("Text", "#8b949e")
                try:
                    st = child.stat()
                    size_bytes = st.st_size
                    mtime = st.st_mtime
                except Exception:
                    size_bytes = 0
                    mtime = 0
                entries.append({
                    "name": name,
                    "path": rel_posix,
                    "kind": "file",
                    "language": lang_name,
                    "color": color,
                    "size_bytes": size_bytes,
                    "modified_at": mtime,
                })
        return entries

    return {
        "ok": True,
        "project_path": project_path,
        "root_name": base_dir.name or "data",
        "entries": _walk(target_dir, 1),
    }


@router.get('/api/code/workspace/file')
def read_workspace_file(project_path: str = ".", path: str = ""):
    """Read a single file from the workspace safely."""
    base_dir = _resolve_workspace_dir(project_path)
    rel = _normalize_apply_relative_path(project_path, path)
    target = (base_dir / Path(*rel.parts)).resolve()
    try:
        target.relative_to(base_dir)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Path escapes workspace.") from exc
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"File not found: {path}")
    size = target.stat().st_size
    if size > 1024 * 1024:
        raise HTTPException(status_code=413, detail="File exceeds 1 MB editor preview limit.")
    content = target.read_text(encoding="utf-8", errors="replace")
    lang_info = EXT_MAP.get(target.suffix.lower())
    lang_name, color = lang_info if lang_info else ("Text", "#8b949e")
    return {
        "ok": True,
        "project_path": project_path,
        "path": rel.as_posix(),
        "name": target.name,
        "language": lang_name,
        "color": color,
        "lines": len(content.splitlines()),
        "size_bytes": size,
        "content": content,
    }


@router.post('/api/code/workspace/file')
def write_workspace_file(req: WorkspaceFileWriteRequest):
    """Create or save a file in the workspace atomically."""
    base_dir = _resolve_workspace_dir(req.project_path)
    rel = _normalize_apply_relative_path(req.project_path, req.path)
    target = (base_dir / Path(*rel.parts)).resolve()
    try:
        target.relative_to(base_dir)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Path escapes workspace.") from exc
    if len(req.content.encode("utf-8")) > 2 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File content exceeds 2 MB limit.")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(req.content, encoding="utf-8")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return {"ok": True, "path": rel.as_posix(), "size_bytes": target.stat().st_size}


@router.post('/api/code/workspace/mkdir')
def create_workspace_dir(req: WorkspaceMkdirRequest):
    """Create a directory inside the workspace."""
    base_dir = _resolve_workspace_dir(req.project_path)
    rel = _validate_safe_rel_path(req.path)
    target = (base_dir / Path(*rel.parts)).resolve()
    try:
        target.relative_to(base_dir)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Path escapes workspace.") from exc
    target.mkdir(parents=True, exist_ok=True)
    return {"ok": True, "path": rel.as_posix()}


@router.delete('/api/code/workspace/item')
def delete_workspace_item(project_path: str = ".", path: str = ""):
    """Delete a file or non-system directory inside the workspace."""
    import shutil
    base_dir = _resolve_workspace_dir(project_path)
    rel = _validate_safe_rel_path(path)
    if rel.as_posix().lower() in _PROTECTED_ROOT_NAMES:
        raise HTTPException(status_code=403, detail="Cannot delete core PerfientOS directory.")
    target = (base_dir / Path(*rel.parts)).resolve()
    try:
        target.relative_to(base_dir)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Path escapes workspace.") from exc
    if not target.exists():
        raise HTTPException(status_code=404, detail=f"Item not found: {path}")
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    return {"ok": True, "deleted": rel.as_posix()}


@router.get('/api/code/workspace/search')
def search_workspace_files(project_path: str = ".", query: str = ""):
    """Search filenames and text content inside the workspace."""
    q = (query or "").strip().lower()
    if not q:
        return {"ok": True, "matches": []}
    base_dir = _resolve_workspace_dir(project_path)
    if not base_dir.is_dir():
        raise HTTPException(status_code=404, detail="Workspace directory not found.")
    ignored_dirs = set(getattr(server, "CODE_CONTEXT_IGNORED_DIRS", set())) | {
        ".git", "__pycache__", "node_modules", ".secrets", ".sandboxes", ".pytest_cache"
    }
    matches: list[dict[str, Any]] = []
    for root, dirs, files in os.walk(base_dir):
        dirs[:] = [d for d in sorted(dirs) if d not in ignored_dirs and not d.startswith(".")]
        for fname in sorted(files):
            if fname.startswith(".") or fname.lower().startswith(".env") or "secret" in fname.lower():
                continue
            fpath = Path(root) / fname
            rel = fpath.relative_to(base_dir).as_posix()
            if q in rel.lower():
                matches.append({"path": rel, "match_type": "filename", "line": 1, "snippet": fname})
            elif fpath.suffix.lower() in EXT_MAP:
                try:
                    text = fpath.read_text(encoding="utf-8", errors="ignore")
                    for idx, line_text in enumerate(text.splitlines(), start=1):
                        if q in line_text.lower():
                            matches.append({
                                "path": rel,
                                "match_type": "content",
                                "line": idx,
                                "snippet": line_text.strip()[:160],
                            })
                            break
                except Exception:
                    pass
            if len(matches) >= 60:
                return {"ok": True, "matches": matches, "truncated": True}
    return {"ok": True, "matches": matches, "truncated": False}


# ---------------------------------------------------------------------------
# PerfientOS Scaffolding, Validation & Live Registration
# ---------------------------------------------------------------------------
def _slugify_id(raw: str) -> str:
    import re
    slug = re.sub(r"[^a-z0-9\-_]+", "-", (raw or "").strip().lower()).strip("-_")
    if not slug:
        raise HTTPException(status_code=400, detail="Invalid identifier; use letters, numbers, or hyphens.")
    return slug


@router.post('/api/code/perfient/scaffold')
def scaffold_perfient_artifact(req: PerfientScaffoldRequest):
    """Scaffold a ready-to-run PerfientOS App, Agent, Workflow, or Skill inside data/."""
    slug = _slugify_id(req.id)
    created_files: list[str] = []

    if req.kind == "app":
        app_dir = APP_MANIFEST_DIR / slug
        if app_dir.exists():
            raise HTTPException(status_code=409, detail=f"App '{slug}' already exists in data/apps/{slug}.")
        (app_dir / "frontend").mkdir(parents=True, exist_ok=True)
        manifest_yaml = (
            f"id: {slug}\n"
            f"name: {json.dumps(req.name)}\n"
            "version: 0.1.0\n"
            f"description: {json.dumps(req.description or f'{req.name} built with Perfient Code Studio.')}\n"
            "author: Perfient User\n"
            f"category: {json.dumps(req.category or 'Productivity')}\n"
            f"icon: {json.dumps(req.icon or '🚀')}\n"
            "entrypoints:\n"
            "  frontend: frontend/index.html\n"
        )
        if req.include_backend:
            (app_dir / "backend").mkdir(parents=True, exist_ok=True)
            manifest_yaml += "  backend: backend/router.py\n"
            router_py = (
                f'"""Backend router for PerfientOS App: {req.name}."""\n'
                "from fastapi import APIRouter\n"
                "from pydantic import BaseModel\n\n"
                f'router = APIRouter(prefix="/api/apps/{slug}", tags=["{req.name}"])\n\n\n'
                "class EchoRequest(BaseModel):\n"
                "    message: str\n\n\n"
                '@router.get("/status")\n'
                "def app_status():\n"
                f'    return {{"app": "{slug}", "status": "online"}}\n\n\n'
                '@router.post("/echo")\n'
                "def app_echo(req: EchoRequest):\n"
                '    return {"ok": True, "reply": req.message}\n'
            )
            (app_dir / "backend" / "__init__.py").write_text("", encoding="utf-8")
            (app_dir / "backend" / "router.py").write_text(router_py, encoding="utf-8")
            created_files.extend(["backend/__init__.py", "backend/router.py"])

        (app_dir / "perfient.yaml").write_text(manifest_yaml, encoding="utf-8")
        index_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{req.name}</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; margin: 0; padding: 24px; background: #0f172a; color: #f8fafc; }}
    .card {{ max-width: 720px; margin: 0 auto; background: #1e293b; border: 1px solid #334155; border-radius: 12px; padding: 24px; }}
    button {{ background: #0284c7; color: #fff; border: none; border-radius: 8px; padding: 10px 16px; cursor: pointer; font-weight: 600; }}
    textarea {{ width: 100%; min-height: 90px; background: #0f172a; color: #f8fafc; border: 1px solid #334155; border-radius: 8px; padding: 10px; margin: 12px 0; }}
    pre {{ background: #0f172a; padding: 12px; border-radius: 8px; overflow-x: auto; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>{req.icon or '🚀'} {req.name}</h1>
    <p>{req.description or 'Built in PerfientOS Code Studio with local AI & scoped storage.'}</p>
    <textarea id="prompt" placeholder="Ask Perfient AI something for this app..."></textarea>
    <button id="run-btn">Run with Perfient AI</button>
    <pre id="out">Ready.</pre>
  </div>
  <script>
    document.getElementById('run-btn').addEventListener('click', async () => {{
      const out = document.getElementById('out');
      out.textContent = 'Thinking...';
      const res = await fetch('/api/app-ai/chat', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ app_id: '{slug}', prompt: document.getElementById('prompt').value || 'Hello!' }})
      }});
      const data = await res.json();
      out.textContent = data.content || JSON.stringify(data, null, 2);
    }});
  </script>
</body>
</html>
"""
        (app_dir / "frontend" / "index.html").write_text(index_html, encoding="utf-8")
        (app_dir / "README.md").write_text(f"# {req.name}\n\n{req.description or 'PerfientOS App'}\n", encoding="utf-8")
        created_files.extend(["perfient.yaml", "frontend/index.html", "README.md"])
        return {"ok": True, "kind": "app", "id": slug, "project_path": f"apps/{slug}", "files": created_files}

    if req.kind == "agent":
        agent_dir = AGENTS_DIR / slug
        if agent_dir.exists():
            raise HTTPException(status_code=409, detail=f"Agent '{slug}' already exists in data/agents/{slug}.")
        agent_dir.mkdir(parents=True, exist_ok=True)
        agent_yaml = (
            f"id: {slug}\n"
            f"name: {json.dumps(req.name)}\n"
            f"description: {json.dumps(req.description or f'Specialized PerfientOS agent: {req.name}')}\n"
            f"icon: {json.dumps(req.icon or '🤖')}\n"
            "tools:\n"
            "  - list_files\n"
            "  - search_files\n"
            "  - read_file\n"
            "skills: []\n"
            "keywords:\n"
            f"  - {slug}\n"
        )
        prompt_md = (
            f"# {req.name}\n\n"
            f"You are {req.name}, a specialized assistant running on PerfientOS.\n\n"
            "## Capabilities\n"
            f"- {req.description or 'Assist the user accurately using available tools and context.'}\n"
        )
        (agent_dir / "agent.yaml").write_text(agent_yaml, encoding="utf-8")
        (agent_dir / "prompt.md").write_text(prompt_md, encoding="utf-8")
        created_files = ["agent.yaml", "prompt.md"]
        return {"ok": True, "kind": "agent", "id": slug, "project_path": f"agents/{slug}", "files": created_files}

    if req.kind == "workflow":
        WORKFLOWS_DIR.mkdir(parents=True, exist_ok=True)
        py_slug = slug.replace("-", "_")
        if req.workflow_format == "yaml":
            wf_file = WORKFLOWS_DIR / f"{slug}.yaml"
            if wf_file.exists():
                raise HTTPException(status_code=409, detail=f"Workflow '{slug}.yaml' already exists.")
            wf_yaml = (
                f"id: {slug}\n"
                f"name: {json.dumps(req.name)}\n"
                f"description: {json.dumps(req.description or f'Automated workflow: {req.name}')}\n"
                f"category: {json.dumps(req.category or 'Automation')}\n"
                "enabled: true\n"
                "trigger_type: manual\n"
                'schedule: ""\n'
                'event_trigger: ""\n'
                "default_inputs:\n"
                '  topic: "Daily Summary"\n'
                "initial_step: step_1\n"
                "steps:\n"
                "  - id: step_1\n"
                "    name: Generate Summary\n"
                "    type: model\n"
                "    config:\n"
                '      prompt: "Summarize {{topic}} concisely."\n'
            )
            wf_file.write_text(wf_yaml, encoding="utf-8")
            return {"ok": True, "kind": "workflow", "id": slug, "project_path": "workflows", "files": [f"{slug}.yaml"]}

        wf_file = WORKFLOWS_DIR / f"{py_slug}.py"
        if wf_file.exists():
            raise HTTPException(status_code=409, detail=f"Workflow '{py_slug}.py' already exists.")
        wf_py = f'''"""PerfientOS Python Workflow: {req.name}"""
WORKFLOW_META = {{
    "id": "{slug}",
    "name": "{req.name}",
    "description": "{req.description or f'Python workflow: {req.name}'}",
    "category": "{req.category or 'Automation'}",
    "trigger_type": "manual",
    "schedule": "",
    "event_trigger": "",
    "default_inputs": {{"topic": "Daily Summary"}},
}}


def run(context: dict) -> dict:
    inputs = context.get("inputs") or {{}}
    topic = inputs.get("topic", "Daily Summary")
    return {{
        "status": "completed",
        "summary": f"Workflow {req.name} executed for topic: {{topic}}",
    }}
'''
        wf_file.write_text(wf_py, encoding="utf-8")
        return {"ok": True, "kind": "workflow", "id": slug, "project_path": "workflows", "files": [f"{py_slug}.py"]}

    # skill
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    skill_file = SKILLS_DIR / f"{slug}.md"
    if skill_file.exists():
        raise HTTPException(status_code=409, detail=f"Skill '{slug}.md' already exists.")
    skill_md = (
        "---\n"
        f"name: {slug}\n"
        f"description: {json.dumps(req.description or f'PerfientOS skill: {req.name}')}\n"
        "tools:\n"
        "  - read_file\n"
        "  - search_files\n"
        "triggers:\n"
        f"  - {slug}\n"
        "---\n\n"
        f"# {req.name}\n\n"
        "1. Inspect the relevant PerfientOS workspace files.\n"
        "2. Execute the requested steps cleanly and verify results.\n"
    )
    skill_file.write_text(skill_md, encoding="utf-8")
    return {"ok": True, "kind": "skill", "id": slug, "project_path": "skills", "files": [f"{slug}.md"]}


@router.post('/api/code/perfient/validate')
def validate_perfient_artifact(req: PerfientValidateRequest):
    """Validate a PerfientOS App, Agent, Workflow, or Skill project before registering."""
    target = _resolve_workspace_dir(req.project_path)
    if not target.exists():
        raise HTTPException(status_code=404, detail=f"Path not found: {req.project_path}")

    checks: list[dict[str, str]] = []
    detected_kind = req.kind
    norm = req.project_path.replace("\\", "/").strip("/")
    if not detected_kind:
        if norm.startswith("apps/") or (target / "perfient.yaml").is_file():
            detected_kind = "app"
        elif norm.startswith("agents/") or (target / "agent.yaml").is_file():
            detected_kind = "agent"
        elif norm.startswith("workflows"):
            detected_kind = "workflow"
        elif norm.startswith("skills"):
            detected_kind = "skill"
        else:
            detected_kind = "app"

    if detected_kind == "app":
        manifest_path = target / "perfient.yaml"
        if manifest_path.is_file() and yaml is not None:
            try:
                m = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
                if m.get("id") and m.get("name"):
                    checks.append({"status": "pass", "message": f"perfient.yaml valid (id={m['id']}, name={m['name']})"})
                else:
                    checks.append({"status": "fail", "message": "perfient.yaml missing required 'id' or 'name'"})
            except Exception as exc:
                checks.append({"status": "fail", "message": f"perfient.yaml parse error: {exc}"})
        else:
            checks.append({"status": "fail", "message": "Missing perfient.yaml manifest"})

        frontend_idx = target / "frontend" / "index.html"
        if frontend_idx.is_file() or (target / "index.html").is_file():
            checks.append({"status": "pass", "message": "Frontend entrypoint (index.html) present"})
        else:
            checks.append({"status": "warn", "message": "No frontend/index.html found"})

        backend_router = target / "backend" / "router.py"
        if backend_router.is_file():
            try:
                ast.parse(backend_router.read_text(encoding="utf-8"), filename=str(backend_router))
                checks.append({"status": "pass", "message": "backend/router.py Python syntax valid"})
            except SyntaxError as exc:
                checks.append({"status": "fail", "message": f"backend/router.py SyntaxError line {exc.lineno}: {exc.msg}"})

    elif detected_kind == "agent":
        ay = target / "agent.yaml"
        if ay.is_file() and yaml is not None:
            try:
                data = yaml.safe_load(ay.read_text(encoding="utf-8")) or {}
                if data.get("id") and data.get("name"):
                    checks.append({"status": "pass", "message": f"agent.yaml valid (id={data['id']})"})
                else:
                    checks.append({"status": "fail", "message": "agent.yaml missing 'id' or 'name'"})
            except Exception as exc:
                checks.append({"status": "fail", "message": f"agent.yaml error: {exc}"})
        else:
            checks.append({"status": "fail", "message": "Missing agent.yaml"})
        if (target / "prompt.md").is_file():
            checks.append({"status": "pass", "message": "prompt.md present"})
        else:
            checks.append({"status": "warn", "message": "No prompt.md found"})

    elif detected_kind == "workflow":
        from workflows.models import WorkflowDefinition
        yaml_files = list(target.glob("*.yaml")) + list(target.glob("*.yml")) if target.is_dir() else ([target] if target.suffix in {".yaml", ".yml"} else [])
        py_files = [p for p in (target.glob("*.py") if target.is_dir() else [target]) if p.name not in {"__init__.py", "engine.py", "models.py", "script_importer.py", "comm_hub_intelligence.py"}]
        for yf in yaml_files:
            if yaml is None:
                continue
            try:
                raw = yaml.safe_load(yf.read_text(encoding="utf-8")) or {}
                WorkflowDefinition.model_validate(raw)
                checks.append({"status": "pass", "message": f"{yf.name}: WorkflowDefinition schema valid"})
            except Exception as exc:
                checks.append({"status": "fail", "message": f"{yf.name}: {exc}"})
        for pf in py_files:
            try:
                ast.parse(pf.read_text(encoding="utf-8"), filename=str(pf))
                checks.append({"status": "pass", "message": f"{pf.name}: Python syntax valid"})
            except SyntaxError as exc:
                checks.append({"status": "fail", "message": f"{pf.name} SyntaxError line {exc.lineno}: {exc.msg}"})
        if not checks:
            checks.append({"status": "warn", "message": "No custom workflow files found to validate."})

    else:  # skill
        md_files = list(target.glob("*.md")) if target.is_dir() else ([target] if target.suffix == ".md" else [])
        for mf in md_files[:20]:
            text = mf.read_text(encoding="utf-8", errors="ignore")
            if text.startswith("---") and "name:" in text[:400]:
                checks.append({"status": "pass", "message": f"{mf.name}: YAML frontmatter present"})
            else:
                checks.append({"status": "warn", "message": f"{mf.name}: missing YAML frontmatter (name/description)"})

    ready = all(c["status"] != "fail" for c in checks) and len(checks) > 0
    return {"ok": True, "kind": detected_kind, "ready": ready, "checks": checks}


@router.post('/api/code/perfient/register')
def register_perfient_artifact(req: PerfientValidateRequest):
    """Hot-register or reload an App, Agent, Workflow, or Skill built in Code Studio."""
    val = validate_perfient_artifact(req)
    if not val["ready"]:
        raise HTTPException(status_code=400, detail={"message": "Validation failed", "checks": val["checks"]})

    target = _resolve_workspace_dir(req.project_path)
    kind = val["kind"]
    details = ""

    if kind == "app":
        from core.apps.manager import app_manager
        info = app_manager.import_package_from_directory(target, allow_update=True)
        try:
            app_manager.mount_app_routes(info.id, fastapi_app=server.app, reload=True)
        except Exception as exc:
            logger.warning(f"Hot-mount warning for {info.id}: {exc}")
        app_manager.reload_platform_integrations()
        details = f"App '{info.id}' registered and mounted at /apps/{info.id}/."
    elif kind == "workflow":
        from workflows.engine import workflow_engine
        workflow_engine.reload_app_workflows()
        details = "Workflows reloaded into PerfientOS Workflow Engine."
    else:
        from core.apps.manager import app_manager
        app_manager.reload_platform_integrations()
        details = f"{kind.capitalize()} platform registry refreshed."

    return {"ok": True, "kind": kind, "message": details, "checks": val["checks"]}
