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
from core.config import DATA_DIR, CODE_RUNNER_IMAGE, CODE_STORAGE_HOST_PATH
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
@router.post('/api/code/apply')
def apply_code_changes(req: CodeApplyRequest):
    if not req.user_approved:
        raise HTTPException(status_code=403, detail="File changes require your approval.")
    project_dir = server._code_project_dir(req.project_path).resolve()
    if sum(len(change.content.encode("utf-8")) for change in req.files) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Code changes exceed the 5 MB request limit.")
    written = []
    for change in req.files:
        relative = PurePosixPath(change.path.replace("\\", "/"))
        if relative.is_absolute() or not relative.parts or any(
            part in {"", ".", "..", ".git", ".perfient-trash"} or part.lower().startswith(".env")
            for part in relative.parts
        ):
            raise HTTPException(status_code=400, detail=f"Unsafe project file path: {change.path}")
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
    logger.info("Applied %d Code file change(s) to the selected Perfient Storage project.", len(written))
    return {"written": written}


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
            target_dir = server._safe_data_path(req.project_path)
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
