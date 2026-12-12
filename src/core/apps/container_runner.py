"""
Generic Containerized App Runner & Scale-to-Zero Lifecycle Manager for PerfientOS.
Runs full-stack Node.js, Python web (FastAPI/Flask/Streamlit/Gradio), and Dockerfile
apps inside hardened Docker containers with network isolation, resource limits,
brokered AI/secret injection, and idle scale-to-zero auto-sleep.
"""
from __future__ import annotations

from collections import deque
import io
import json
import logging
import os
import platform
import re
import secrets
import socket
import tarfile
import threading
import time
from pathlib import Path
from typing import Any

import yaml

from core.apps.models import AppManifest, AppPermissions

logger = logging.getLogger(__name__)

_EXCLUDE_IMAGE_DIRS = {"node_modules", ".git", "__pycache__", ".pytest_cache"}
_BUILD_STEP_RE = re.compile(r"^Step\s+(\d+)/(\d+)\s*:\s*(.+)$", re.IGNORECASE)
_COMPOSE_FILENAMES = (
    "docker-compose.yml",
    "docker-compose.yaml",
    "compose.yml",
    "compose.yaml",
    "compose.example.yml",
    "compose.example.yaml",
    "docker-compose.example.yml",
    "docker-compose.example.yaml",
)
_AUTO_SECRET_NAME_TOKENS = (
    "SECRET",
    "PEPPER",
    "STAGING_KEY",
    "SIGNING_KEY",
    "ENCRYPTION_KEY",
    "SESSION_KEY",
    "JWT",
    "PASSWORD",
    "SALT",
    "COOKIE_KEY",
)
_EXTERNAL_KEY_PREFIXES = (
    "OPENAI_",
    "ANTHROPIC_",
    "GEMINI_",
    "GOOGLE_",
    "RESEND_",
    "STRIPE_",
    "AWS_",
    "GITHUB_",
    "SMTP_",
    "SENDGRID_",
    "TWILIO_",
)
_INFRA_IMAGE_HINTS = (
    "postgres",
    "mysql",
    "mariadb",
    "mongo",
    "redis",
    "valkey",
    "memcached",
    "minio",
    "mailhog",
    "adminer",
    "pgadmin",
)
_COMPOSE_VAR_RE = re.compile(
    r"\$\$|\$\{([A-Za-z_][A-Za-z0-9_]*)(?:(:-[^}]*|-[^}]*|:\?[^}]*|\?[^}]*))?\}"
)


_COMPOSE_SUBDIRS = ("docker/compose", "docker", "_docker", "deploy", "compose")
_SUBDIR_COMPOSE_FILENAMES = (
    "docker-compose.yml",
    "docker-compose.yaml",
    "compose.yml",
    "compose.yaml",
    "docker-compose.sqlite.yml",
    "docker-compose.sqlite.yaml",
    "compose.sqlite.yml",
    "compose.sqlite.yaml",
    "docker-compose.postgres.yml",
    "docker-compose.postgres.yaml",
    "docker-compose.mariadb.yml",
    "docker-compose.mariadb.yaml",
)
_INSECURE_PLACEHOLDER_SECRETS = {
    "",
    "change-me",
    "changeme",
    "change_me",
    "replace-me",
    "replace_me",
    "your-secret-here",
    "your_secret_here",
    "secret",
    "default",
    "insecure",
    "placeholder",
}


def find_compose_file(app_dir: Path) -> Path | None:
    """Return the first production compose file at root or standard compose subdirectories."""
    for name in _COMPOSE_FILENAMES:
        candidate = app_dir / name
        if candidate.is_file():
            return candidate
    for subdir in _COMPOSE_SUBDIRS:
        base = app_dir / subdir
        if not base.is_dir():
            continue
        for name in _SUBDIR_COMPOSE_FILENAMES:
            candidate = base / name
            if candidate.is_file():
                return candidate
    return None


_DOCKERFILE_CANDIDATES = (
    "Dockerfile",
    "docker/Dockerfile",
    "_docker/Dockerfile",
    "build/Dockerfile",
    "deploy/Dockerfile",
)


def find_dockerfile(app_dir: Path) -> Path | None:
    """Return the first production Dockerfile at root or standard Docker subdirs."""
    for rel in _DOCKERFILE_CANDIDATES:
        candidate = app_dir / rel
        if candidate.is_file():
            return candidate
    return None


_SYSTEM_STORAGE_SKIP_EXACT = {
    "/",
    "/etc",
    "/tmp",
    "/var",
    "/proc",
    "/sys",
    "/dev",
    "/bin",
    "/sbin",
    "/usr",
    "/lib",
    "/lib64",
    "/boot",
    "/app-data",
    "/perfient-storage",
    "/config",
    "/root",
}


def _is_valid_app_storage_target(path_str: str) -> bool:
    p = str(path_str or "").strip().rstrip("/") or "/"
    if not p.startswith("/") or "\x00" in p or ".." in p.split("/"):
        return False
    if p in _SYSTEM_STORAGE_SKIP_EXACT:
        return False
    protected_prefixes = (
        "/etc/",
        "/proc/",
        "/sys/",
        "/dev/",
        "/bin/",
        "/sbin/",
        "/usr/bin/",
        "/usr/sbin/",
        "/usr/lib/",
        "/usr/lib64/",
        "/usr/include/",
        "/usr/share/",
        "/usr/local/bin/",
        "/usr/local/lib/",
        "/lib/",
        "/lib64/",
        "/boot/",
        "/root/",
        "/tmp/",
        "/var/run/",
        "/home/",
        "/app-data/",
        "/perfient-storage/",
        "/config/",
    )
    if p.startswith(protected_prefixes) or p == "/var/run":
        return False
    return True


def detect_container_storage_targets(app_dir: Path | None) -> list[str]:
    """Detect non-system user file paths declared by a container app (e.g. /srv, /media)."""
    if app_dir is None or not app_dir.is_dir():
        return []
    targets: list[str] = []

    def _add(raw_path: str) -> None:
        cleaned = str(raw_path or "").strip().rstrip("/")
        if _is_valid_app_storage_target(cleaned) and cleaned not in targets:
            targets.append(cleaned)

    df_path = find_dockerfile(app_dir)
    if df_path is not None and df_path.is_file():
        df_text = re.sub(r"\\\r?\n", " ", df_path.read_text(encoding="utf-8", errors="ignore"))
        for line in df_text.splitlines():
            m = re.match(r"^\s*VOLUME\s+(.+)$", line, re.IGNORECASE)
            if not m:
                continue
            raw_vol = m.group(1).strip()
            if raw_vol.startswith("["):
                try:
                    parsed = json.loads(raw_vol)
                    if isinstance(parsed, list):
                        for item in parsed:
                            if isinstance(item, str):
                                _add(item)
                except Exception:
                    pass
            else:
                for tok in raw_vol.split():
                    _add(tok.strip("\"'"))

    for rel_cfg in ("config.yaml", "backend/config.yaml", "config/config.yaml"):
        cfg_file = app_dir / rel_cfg
        if not cfg_file.is_file():
            continue
        try:
            doc = yaml.safe_load(cfg_file.read_text(encoding="utf-8", errors="ignore")) or {}
        except Exception:
            continue
        if not isinstance(doc, dict):
            continue
        src_lists = []
        if isinstance(doc.get("server"), dict) and isinstance(doc["server"].get("sources"), list):
            src_lists.append(doc["server"]["sources"])
        if isinstance(doc.get("sources"), list):
            src_lists.append(doc["sources"])
        for src_list in src_lists:
            for item in src_list:
                if isinstance(item, dict) and isinstance(item.get("path"), str):
                    _add(item["path"])
    return targets


def _iter_yaml_strings(node: Any):
    """Yield every string value inside a parsed YAML tree."""
    if isinstance(node, dict):
        for v in node.values():
            yield from _iter_yaml_strings(v)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_yaml_strings(item)
    elif isinstance(node, str):
        yield node


def _filter_active_compose_services(raw_services: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return compose services excluding optional profile-gated services (matching default `docker compose up`)."""
    active: dict[str, dict[str, Any]] = {}
    for name, cfg in (raw_services or {}).items():
        if not isinstance(cfg, dict):
            continue
        profiles = cfg.get("profiles")
        if profiles:
            continue
        active[str(name)] = cfg
    return active


def _parse_compose_duration_ns(val: Any) -> int | None:
    """Convert Docker Compose duration strings like '5s' or '1m' into nanoseconds."""
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        return int(float(val) * 1_000_000_000)
    text = str(val).strip().lower()
    m = re.match(r"^(\d+(?:\.\d+)?)\s*(ns|us|ms|s|m|h)?$", text)
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2) or "s"
    mult = {
        "ns": 1,
        "us": 1_000,
        "ms": 1_000_000,
        "s": 1_000_000_000,
        "m": 60_000_000_000,
        "h": 3_600_000_000_000,
    }[unit]
    return int(num * mult)


def _parse_compose_healthcheck(raw_hc: Any) -> dict[str, Any] | None:
    """Translate a compose service `healthcheck` block into Docker SDK Healthcheck format."""
    if not isinstance(raw_hc, dict) or raw_hc.get("disable"):
        return None
    raw_test = raw_hc.get("test")
    if isinstance(raw_test, str):
        test_cmd = ["CMD-SHELL", raw_test]
    elif isinstance(raw_test, list):
        test_cmd = [str(item) for item in raw_test]
    else:
        return None
    hc: dict[str, Any] = {"Test": test_cmd}
    interval_ns = _parse_compose_duration_ns(raw_hc.get("interval"))
    if interval_ns:
        hc["Interval"] = interval_ns
    timeout_ns = _parse_compose_duration_ns(raw_hc.get("timeout"))
    if timeout_ns:
        hc["Timeout"] = timeout_ns
    start_ns = _parse_compose_duration_ns(raw_hc.get("start_period"))
    if start_ns:
        hc["StartPeriod"] = start_ns
    if raw_hc.get("retries") is not None:
        try:
            hc["Retries"] = int(raw_hc["retries"])
        except Exception:
            pass
    return hc


def resolve_compose_env_vars(
    compose_text: str,
    existing_env: dict[str, str],
) -> tuple[dict[str, str], dict[str, str], list[str]]:
    """Inspect compose variable placeholders, auto-generate internal secrets, and report missing external keys."""
    merged = {str(k): str(v) for k, v in (existing_env or {}).items() if v is not None}
    auto_generated: dict[str, str] = {}
    missing_required: list[str] = []

    try:
        parsed = yaml.safe_load(compose_text or "")
        if isinstance(parsed, dict):
            svcs = parsed.get("services")
            target_node = _filter_active_compose_services(svcs) if isinstance(svcs, dict) else parsed
            candidates = list(_iter_yaml_strings(target_node))
        else:
            candidates = []
    except Exception:
        candidates = [
            "\n".join(ln for ln in (compose_text or "").splitlines() if not ln.lstrip().startswith("#"))
        ]

    for text_chunk in candidates:
        for match in _COMPOSE_VAR_RE.finditer(text_chunk):
            var_name = match.group(1)
            modifier = match.group(2) or ""
            if not var_name:
                continue
            is_required = modifier.startswith((":?", "?"))
            if not is_required:
                continue
            present = var_name in merged if modifier.startswith("?") else bool(str(merged.get(var_name, "")).strip())
            if present:
                continue

            upper_name = var_name.upper()
            is_external = upper_name.startswith(_EXTERNAL_KEY_PREFIXES)
            is_internal_secret = any(tok in upper_name for tok in _AUTO_SECRET_NAME_TOKENS)
            if is_internal_secret and not is_external:
                val = secrets.token_hex(32)
                merged[var_name] = val
                auto_generated[var_name] = val
            elif var_name not in missing_required:
                missing_required.append(var_name)

    return merged, auto_generated, missing_required


def interpolate_compose_value(value: Any, env_map: dict[str, str]) -> Any:
    """Recursively interpolate Docker Compose `${VAR}` expressions inside parsed YAML values."""
    if isinstance(value, dict):
        return {k: interpolate_compose_value(v, env_map) for k, v in value.items()}
    if isinstance(value, list):
        return [interpolate_compose_value(item, env_map) for item in value]
    if not isinstance(value, str):
        return value

    def _replace(match: re.Match[str]) -> str:
        raw = match.group(0)
        if raw == "$$":
            return "$"
        name = match.group(1) or ""
        modifier = match.group(2) or ""
        is_set = name in env_map
        val = env_map.get(name, "")
        if modifier.startswith(":-"):
            return val if val else modifier[2:]
        if modifier.startswith("-"):
            return val if is_set else modifier[1:]
        if modifier.startswith(":?"):
            if not val:
                raise ValueError(f"Missing required variable {name}: {modifier[2:]}")
            return val
        if modifier.startswith("?"):
            if not is_set:
                raise ValueError(f"Missing required variable {name}: {modifier[1:]}")
            return val
        return val

    return _COMPOSE_VAR_RE.sub(_replace, value)


def _extract_compose_container_port(svc: dict[str, Any]) -> int | None:
    for entry in svc.get("ports") or []:
        if isinstance(entry, dict) and entry.get("target"):
            try:
                return int(entry["target"])
            except Exception:
                continue
        text = str(entry).split("/")[0].strip()
        if not text:
            continue
        parts = [p for p in text.split(":") if p]
        if parts:
            try:
                return int(parts[-1])
            except Exception:
                continue
    for entry in svc.get("expose") or []:
        try:
            return int(str(entry).split("/")[0].strip())
        except Exception:
            continue
    return None


def _is_infra_service(svc_name: str, svc: dict[str, Any]) -> bool:
    img = str(svc.get("image") or "").lower()
    if any(hint in img for hint in _INFRA_IMAGE_HINTS):
        return True
    return svc_name.lower() in {"db", "postgres", "mysql", "mariadb", "mongo", "redis", "valkey", "memcached"}


def select_primary_compose_service(services: dict[str, dict[str, Any]]) -> tuple[str, int]:
    """Choose the HTTP-facing primary service and container port from a compose services dict."""
    if not services:
        raise ValueError("Compose file defines no services.")
    non_infra = [name for name, cfg in services.items() if isinstance(cfg, dict) and not _is_infra_service(name, cfg)]
    candidates = non_infra or [name for name, cfg in services.items() if isinstance(cfg, dict)]

    # Prefer candidate with explicit published ports
    for name in candidates:
        port = _extract_compose_container_port(services[name])
        if port and services[name].get("ports"):
            return name, port

    for preferred in ("app", "web", "frontend", "server", "api"):
        if preferred in candidates:
            return preferred, _extract_compose_container_port(services[preferred]) or 3000

    first = candidates[0]
    return first, _extract_compose_container_port(services[first]) or 3000


def topo_sort_compose_services(services: dict[str, dict[str, Any]]) -> list[str]:
    """Order compose services so depends_on targets start before dependent services."""
    ordered: list[str] = []
    visiting: set[str] = set()
    visited: set[str] = set()

    def _visit(name: str) -> None:
        if name in visited or name in visiting:
            return
        visiting.add(name)
        cfg = services.get(name) or {}
        deps = cfg.get("depends_on") or []
        dep_names = list(deps.keys()) if isinstance(deps, dict) else list(deps) if isinstance(deps, list) else []
        for dep in dep_names:
            if dep in services:
                _visit(dep)
        visiting.discard(name)
        visited.add(name)
        ordered.append(name)

    for svc_name in services:
        _visit(svc_name)
    return ordered


def _parse_compose_env_map(raw_env: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    if isinstance(raw_env, dict):
        for k, v in raw_env.items():
            if v is not None:
                out[str(k)] = str(v)
    elif isinstance(raw_env, list):
        for item in raw_env:
            text = str(item)
            if "=" in text:
                k, v = text.split("=", 1)
                out[k.strip()] = v
    return out


def _parse_compose_env_files(raw_env_file: Any, compose_dir: Path, app_dir: Path) -> dict[str, str]:
    """Load key=value entries from compose env_file specs while confining paths inside app_dir."""
    if not raw_env_file:
        return {}
    entries = raw_env_file if isinstance(raw_env_file, list) else [raw_env_file]
    app_root = app_dir.resolve()
    out: dict[str, str] = {}
    for entry in entries:
        rel_path = entry.get("path") if isinstance(entry, dict) else entry
        rel_str = str(rel_path or "").strip()
        if not rel_str:
            continue
        candidate = (compose_dir / rel_str).resolve()
        if not candidate.is_relative_to(app_root) or not candidate.is_file():
            continue
        try:
            for raw_line in candidate.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.startswith("export "):
                    line = line[7:].strip()
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in {"'", '"'}:
                    v = v[1:-1]
                if k:
                    out[k] = v
        except Exception:
            continue
    return out


def _replace_placeholder_internal_secrets(
    app_id: str,
    env_map: dict[str, str],
    persisted_secrets: dict[str, str] | None = None,
) -> dict[str, str]:
    """Replace insecure placeholder internal secrets (e.g. change-me) and persist generated values."""
    persisted = persisted_secrets or {}
    newly_generated: dict[str, str] = {}
    for k, v in list(env_map.items()):
        upper_key = str(k).upper()
        if not any(tok in upper_key for tok in _AUTO_SECRET_NAME_TOKENS) or upper_key.startswith(
            _EXTERNAL_KEY_PREFIXES
        ):
            continue
        if str(v or "").strip().lower() not in _INSECURE_PLACEHOLDER_SECRETS:
            continue
        existing = str(persisted.get(k, "")).strip()
        if existing and existing.lower() not in _INSECURE_PLACEHOLDER_SECRETS:
            env_map[k] = existing
        else:
            val = secrets.token_urlsafe(48)
            env_map[k] = val
            persisted[k] = val
            newly_generated[k] = val

    if newly_generated:
        try:
            from core.apps.secrets_store import set_app_secrets

            set_app_secrets(app_id, newly_generated)
        except Exception as exc:
            logger.debug("Could not persist generated secrets for '%s': %s", app_id, exc)
    return env_map


def generate_dockerfile(app_dir: Path, archetype: str) -> tuple[str, int]:
    """Return (dockerfile_content, container_port) for node_fullstack, python_web, or Dockerfile apps."""
    existing_df = find_dockerfile(app_dir)
    if existing_df is not None:
        content = existing_df.read_text(encoding="utf-8", errors="ignore")
        expose_match = re.search(r"(?im)^\s*EXPOSE\s+(\d+)", content)
        if expose_match:
            return content, int(expose_match.group(1))
        default_port = 3000 if archetype == "node_fullstack" else 8000
        return content, default_port

    if archetype == "node_fullstack":
        pkg: dict[str, Any] = {}
        pkg_file = app_dir / "package.json"
        if pkg_file.is_file():
            try:
                pkg = json.loads(pkg_file.read_text(encoding="utf-8", errors="ignore")) or {}
            except Exception:
                pkg = {}
        scripts = pkg.get("scripts") or {}
        deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}

        build_step = "RUN npm run build\n" if "build" in scripts else ""
        if "start" in scripts:
            cmd = '["npm", "run", "start"]'
        elif (app_dir / "server.ts").is_file():
            cmd = '["npx", "tsx", "server.ts"]'
        elif (app_dir / "server.js").is_file():
            cmd = '["node", "server.js"]'
        elif (app_dir / "app.js").is_file():
            cmd = '["node", "app.js"]'
        elif "next" in deps:
            cmd = '["npx", "next", "start", "-p", "3000", "-H", "0.0.0.0"]'
        else:
            cmd = '["npm", "run", "dev", "--", "--host", "0.0.0.0", "--port", "3000"]'

        dockerfile = (
            "FROM node:22-alpine\n"
            "WORKDIR /app\n"
            "COPY package*.json ./\n"
            "RUN npm install --no-audit --no-fund || npm install --no-audit --no-fund --legacy-peer-deps\n"
            "COPY . .\n"
            f"{build_step}"
            "RUN mkdir -p /app-data && chown -R node:node /app /app-data\n"
            "USER node\n"
            "ENV PORT=3000 HOSTNAME=0.0.0.0 NODE_ENV=production\n"
            "EXPOSE 3000\n"
            f"CMD {cmd}\n"
        )
        return dockerfile, 3000

    # python_web default
    req_txt = ""
    if (app_dir / "requirements.txt").is_file():
        req_txt = (app_dir / "requirements.txt").read_text(encoding="utf-8", errors="ignore").lower()
    py_text = (app_dir / "pyproject.toml").read_text(encoding="utf-8", errors="ignore").lower() if (app_dir / "pyproject.toml").is_file() else ""
    combined_deps = req_txt + "\n" + py_text

    entry_file = next(
        (f for f in ("app.py", "main.py", "server.py", "streamlit_app.py") if (app_dir / f).is_file()),
        "app.py",
    )
    entry_code = (app_dir / entry_file).read_text(encoding="utf-8", errors="ignore").lower() if (app_dir / entry_file).is_file() else ""

    port = 8000
    if "streamlit" in combined_deps or "import streamlit" in entry_code or entry_file == "streamlit_app.py":
        port = 8501
        cmd = f'["streamlit", "run", "{entry_file}", "--server.port=8501", "--server.address=0.0.0.0", "--server.headless=true"]'
    elif "gradio" in combined_deps or "import gradio" in entry_code:
        port = 7860
        cmd = f'["python", "{entry_file}"]'
    elif "fastapi" in combined_deps or "uvicorn" in combined_deps or "fastapi(" in entry_code:
        mod = Path(entry_file).stem
        cmd = f'["uvicorn", "{mod}:app", "--host", "0.0.0.0", "--port", "8000"]'
    else:
        cmd = f'["python", "{entry_file}"]'

    install_line = (
        "RUN pip install --no-cache-dir -r requirements.txt\n"
        if (app_dir / "requirements.txt").is_file()
        else "RUN pip install --no-cache-dir .\n"
        if (app_dir / "pyproject.toml").is_file()
        else ""
    )

    dockerfile = (
        "FROM python:3.12-slim\n"
        "WORKDIR /app\n"
        "COPY . .\n"
        f"{install_line}"
        "RUN useradd -m -u 10001 perfientapp && mkdir -p /app-data && chown -R perfientapp:perfientapp /app /app-data\n"
        "USER perfientapp\n"
        f"ENV PORT={port} GRADIO_SERVER_NAME=0.0.0.0 GRADIO_SERVER_PORT={port}\n"
        f"EXPOSE {port}\n"
        f"CMD {cmd}\n"
    )
    return dockerfile, port


def _is_executable_script(fpath: Path, arcname: str) -> bool:
    """Return True for bin/* tools, shell scripts, and shebang scripts needing +x inside Docker."""
    norm = arcname.replace("\\", "/")
    if norm.startswith("bin/") or "/bin/" in norm or norm.endswith(".sh"):
        return True
    try:
        with open(fpath, "rb") as fh:
            return fh.read(2) == b"#!"
    except Exception:
        return False


def _consume_flag_token(text: str) -> tuple[str, str] | None:
    """Consume one leading `--flag[=value]` token from a Dockerfile instruction prefix."""
    stripped = text.lstrip()
    if not stripped.startswith("--"):
        return None
    i = 0
    in_quote: str | None = None
    n = len(stripped)
    while i < n:
        ch = stripped[i]
        if in_quote:
            if ch == in_quote:
                in_quote = None
        elif ch in ('"', "'"):
            in_quote = ch
        elif ch.isspace():
            break
        i += 1
    return stripped[:i], stripped[i:].lstrip()


def _is_buildkit_ephemeral_mount(token: str) -> bool:
    """Return True for BuildKit cache/tmpfs `--mount=` flags safe to drop on legacy builder."""
    if not token.lower().startswith("--mount="):
        return False
    spec = token.split("=", 1)[1].strip().strip("\"'")
    return any(part.strip().lower() in {"type=cache", "type=tmpfs"} for part in spec.split(","))


def _is_buildkit_dynamic_platform_flag(token: str) -> bool:
    """Return True for BuildKit dynamic `--platform=$...` flags (e.g. $BUILDPLATFORM/$TARGETPLATFORM)."""
    if not token.lower().startswith("--platform="):
        return False
    spec = token.split("=", 1)[1].strip().strip("\"'")
    return "$" in spec or not spec


def _normalize_docker_arch(raw_arch: str) -> tuple[str, str]:
    arch = str(raw_arch or "").strip().lower()
    if arch in {"x86_64", "amd64", "x64"}:
        return ("amd64", "")
    if arch in {"aarch64", "arm64"}:
        return ("arm64", "")
    if arch in {"armv7l", "armv7", "armhf", "arm"}:
        return ("arm", "v7")
    if arch in {"armv6l", "armv6"}:
        return ("arm", "v6")
    return (arch or "amd64", "")


def _resolve_docker_platform_buildargs(client: Any = None) -> dict[str, str]:
    """Provide BuildKit-standard TARGETARCH/BUILDPLATFORM args for legacy Docker builder."""
    os_name = "linux"
    raw_arch = ""
    if client is not None:
        try:
            ver = client.version() or {}
            if isinstance(ver, dict):
                os_name = str(ver.get("Os") or os_name).strip().lower() or "linux"
                raw_arch = str(ver.get("Arch") or "").strip()
        except Exception:
            pass
        if not raw_arch:
            try:
                info = client.info() or {}
                if isinstance(info, dict):
                    raw_arch = str(info.get("Architecture") or "").strip()
            except Exception:
                pass
    if not raw_arch:
        raw_arch = platform.machine()
    arch, variant = _normalize_docker_arch(raw_arch)
    plat = f"{os_name}/{arch}/{variant}" if variant else f"{os_name}/{arch}"
    return {
        "BUILDPLATFORM": plat,
        "TARGETPLATFORM": plat,
        "BUILDOS": os_name,
        "TARGETOS": os_name,
        "BUILDARCH": arch,
        "TARGETARCH": arch,
        "BUILDVARIANT": variant,
        "TARGETVARIANT": variant,
    }


def _extract_build_error_tail(exc: Exception, max_lines: int = 30) -> str:
    """Extract clean log tail from docker.errors.BuildError.build_log when available."""
    raw_log = getattr(exc, "build_log", None)
    if not raw_log:
        return ""
    lines: list[str] = []
    try:
        for entry in raw_log:
            if isinstance(entry, dict):
                chunk = entry.get("stream") or entry.get("error") or entry.get("status") or ""
            else:
                chunk = str(entry)
            text = str(chunk).strip()
            if text:
                lines.extend(text.splitlines())
    except Exception:
        return ""
    if not lines:
        return ""
    return "\n".join(lines[-max_lines:])[-3000:]


def sanitize_dockerfile_for_legacy_builder(dockerfile_content: str) -> str:
    """
    Strip BuildKit-only optimization flags (`# syntax=...`, `FROM --platform=$...`,
    `RUN --mount=type=cache/tmpfs`, and `COPY/ADD --link`) for legacy builder.
    """
    if not dockerfile_content:
        return dockerfile_content

    out_lines: list[str] = []
    prefix_kind: str | None = None

    for raw_line in dockerfile_content.splitlines():
        if prefix_kind is None and re.match(r"^\s*#\s*syntax\s*=", raw_line, re.IGNORECASE):
            continue

        stripped = raw_line.strip()
        if prefix_kind is not None and (not stripped or stripped.startswith("#")):
            out_lines.append(raw_line)
            continue

        line_rstripped = raw_line.rstrip()
        has_cont = line_rstripped.endswith("\\")
        body = line_rstripped[:-1].rstrip() if has_cont else line_rstripped

        start_indent = ""
        start_kw = ""
        rest = body

        if prefix_kind is None:
            m = re.match(r"^(\s*)(FROM|RUN|COPY|ADD)(?=\s|$)(.*)$", body, re.IGNORECASE)
            if not m:
                out_lines.append(raw_line)
                continue
            start_indent = m.group(1)
            start_kw = m.group(2).upper()
            prefix_kind = start_kw
            rest = m.group(3).lstrip()
        else:
            start_indent = raw_line[: len(raw_line) - len(raw_line.lstrip())]
            rest = body.lstrip()

        kept_tokens: list[str] = []
        while True:
            consumed = _consume_flag_token(rest)
            if consumed is None:
                break
            tok, rest = consumed
            if prefix_kind == "FROM" and _is_buildkit_dynamic_platform_flag(tok):
                continue
            if prefix_kind == "RUN" and _is_buildkit_ephemeral_mount(tok):
                continue
            if prefix_kind in {"COPY", "ADD"} and tok.lower() == "--link":
                continue
            kept_tokens.append(tok)

        remainder = rest.strip()
        if remainder:
            # Flag prefix ended once the command / path / JSON array began.
            next_prefix_kind = None
        else:
            next_prefix_kind = prefix_kind if has_cont else None

        if start_kw:
            parts = [start_kw]
            if kept_tokens:
                parts.append(" ".join(kept_tokens))
            if remainder:
                parts.append(remainder)
            rebuilt = f"{start_indent}{' '.join(parts)}"
            if has_cont:
                rebuilt += " \\"
            out_lines.append(rebuilt)
        else:
            if not kept_tokens and not remainder:
                # Entire continuation line was a stripped flag (e.g. `  --mount=type=cache,... \`).
                prefix_kind = next_prefix_kind
                continue
            parts = []
            if kept_tokens:
                parts.append(" ".join(kept_tokens))
            if remainder:
                parts.append(remainder)
            rebuilt = f"{start_indent}{' '.join(parts)}"
            if has_cont:
                rebuilt += " \\"
            out_lines.append(rebuilt)

        prefix_kind = next_prefix_kind

    trailing_nl = "\n" if dockerfile_content.endswith("\n") else ""
    return "\n".join(out_lines) + trailing_nl


def _build_context_tar(app_dir: Path, dockerfile_content: str) -> bytes:
    """Create a Docker build context tar in memory, sanitizing and injecting Dockerfile."""
    buf = io.BytesIO()
    raw_dockerfile = dockerfile_content
    if not raw_dockerfile and (app_dir / "Dockerfile").is_file():
        raw_dockerfile = (app_dir / "Dockerfile").read_text(encoding="utf-8", errors="ignore")
    effective_dockerfile = (
        sanitize_dockerfile_for_legacy_builder(raw_dockerfile) if raw_dockerfile else ""
    )

    with tarfile.open(fileobj=buf, mode="w") as tf:
        for root, dirs, files in os.walk(app_dir):
            dirs[:] = [d for d in dirs if d not in _EXCLUDE_IMAGE_DIRS]
            for fname in files:
                fpath = Path(root) / fname
                if fpath.is_symlink():
                    continue
                arcname = fpath.relative_to(app_dir).as_posix()
                if effective_dockerfile and arcname == "Dockerfile":
                    continue
                tarinfo = tf.gettarinfo(str(fpath), arcname=arcname)
                if _is_executable_script(fpath, arcname):
                    tarinfo.mode = (tarinfo.mode | 0o755) & 0o777
                with open(fpath, "rb") as fh:
                    tf.addfile(tarinfo, fh)
        if effective_dockerfile:
            raw = effective_dockerfile.encode("utf-8")
            info = tarfile.TarInfo(name="Dockerfile")
            info.size = len(raw)
            tf.addfile(info, io.BytesIO(raw))
    buf.seek(0)
    return buf.getvalue()


class ContainerAppRunner:
    """Manages hardened per-app Docker containers and idle scale-to-zero lifecycles."""

    IDLE_SLEEP_SECONDS = max(60, int(os.environ.get("PERFIENT_APP_IDLE_SLEEP_SECONDS", "900") or "900"))

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_activity: dict[str, float] = {}
        self._app_ports: dict[str, int] = {}
        self._runtime_states: dict[str, dict[str, Any]] = {}
        self._active_builds: set[str] = set()
        self._reaper_started = False

    def set_runtime_state(self, app_id: str, status: str, detail: str = "", extra: dict[str, Any] | None = None) -> None:
        payload: dict[str, Any] = {"status": status, "detail": detail, "updated_at": time.time()}
        if extra:
            payload.update(extra)
        with self._lock:
            self._runtime_states[app_id] = payload

    def get_runtime_state(self, app_id: str) -> dict[str, Any] | None:
        with self._lock:
            st = self._runtime_states.get(app_id)
            return dict(st) if st else None

    def _get_self_container(self, client):
        candidates = []
        try:
            host = socket.gethostname().strip()
            if host:
                candidates.append(host)
        except Exception:
            pass
        if "core_os_backend" not in candidates:
            candidates.append("core_os_backend")
        for cid in candidates:
            try:
                return client.containers.get(cid)
            except Exception:
                continue
        return None

    def _resolve_host_mount_spec(self, client, container_path: Path) -> tuple[str, str] | None:
        """Translate a container path to a Docker (source, type) spec supporting bind mounts & named volumes."""
        if not os.path.exists("/.dockerenv"):
            return (str(container_path), "bind")
        self_container = self._get_self_container(client) if client is not None else None
        if not self_container:
            return None
        try:
            self_container.reload()
            mounts = self_container.attrs.get("Mounts") or []
            target_posix = container_path.as_posix().rstrip("/")
            best_mount = None
            best_len = -1
            for m in mounts:
                m_type = (m.get("Type") or "").lower()
                if m_type not in {"bind", "volume"}:
                    continue
                dest = str(m.get("Destination") or "").rstrip("/")
                src = str(m.get("Source") or "").rstrip("/")
                vol_name = str(m.get("Name") or "").strip()
                if not dest or (not src and not vol_name):
                    continue
                if target_posix == dest or target_posix.startswith(dest + "/"):
                    if len(dest) > best_len:
                        best_len = len(dest)
                        best_mount = (m_type, dest, src, vol_name)
            if best_mount:
                m_type, dest, src, vol_name = best_mount
                suffix = target_posix[len(dest):].lstrip("/")
                if m_type == "volume" and not suffix and vol_name:
                    return (vol_name, "volume")
                if src:
                    return (f"{src}/{suffix}" if suffix else src, "bind")
        except Exception:
            pass
        return None

    def _translate_to_host_bind_path(self, client, container_path: Path) -> str | None:
        """Translate a container path (e.g. /opt/perfient/data/...) to host path or named volume via self mounts."""
        spec = self._resolve_host_mount_spec(client, container_path)
        return spec[0] if spec else None

    @staticmethod
    def container_name(app_id: str) -> str:
        safe = re.sub(r"[^a-z0-9_]", "_", app_id.lower())
        return f"perfient_app_{safe}"

    @staticmethod
    def image_tag(app_id: str) -> str:
        safe = re.sub(r"[^a-z0-9_-]", "-", app_id.lower())
        return f"perfient-app-{safe}:local"

    def record_app_traffic(self, app_id: str, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            self._last_activity[app_id] = ts

    def get_app_port(self, app_id: str, default: int = 8000) -> int:
        with self._lock:
            return self._app_ports.get(app_id, default)

    def _get_docker_client(self, timeout: int = 60):
        import docker  # type: ignore

        client = docker.from_env(timeout=timeout)
        client.ping()
        return client

    def _ensure_network(self, client, outbound: bool) -> str:
        net_name = "perfient-apps" if outbound else "perfient-apps-isolated"
        try:
            net = client.networks.get(net_name)
        except Exception:
            net = client.networks.create(net_name, driver="bridge", internal=not outbound)

        # Ensure current core_os_backend container can reach isolated app containers directly
        self_container = self._get_self_container(client)
        if self_container is not None:
            try:
                self_container.reload()
                attached_nets = ((self_container.attrs.get("NetworkSettings") or {}).get("Networks") or {})
                if net_name not in attached_nets:
                    net.connect(self_container)
            except Exception:
                pass
        return net_name

    def _compose_container_env(self, app_id: str, port: int, permissions: AppPermissions) -> dict[str, str]:
        from core.apps.ai_bridge import issue_app_ai_token
        from core.apps.secrets_store import get_app_secrets_decrypted, set_app_secrets

        env: dict[str, str] = {
            "PORT": str(port),
            "DATA_DIR": "/app-data",
            "PERFIENT_STORAGE_DIR": "/perfient-storage",
            "PERFIENT_FILES_API_URL": f"http://perfient-core-os:5001/api/apps/{app_id}/files",
            "APP_URL": f"http://127.0.0.1:8081/apps/{app_id}",
        }
        decrypted = get_app_secrets_decrypted(app_id, include_reserved=False)
        for k, v in decrypted.items():
            env[k] = v

        # Auto-provision detected internal framework secrets (e.g. SECRET_KEY_BASE) when unset
        auto_secrets: dict[str, str] = {}
        for var_name in permissions.env_vars_detected or []:
            key = str(var_name).strip()
            if not key or str(env.get(key, "")).strip():
                continue
            upper_key = key.upper()
            if any(tok in upper_key for tok in _AUTO_SECRET_NAME_TOKENS) and not upper_key.startswith(
                _EXTERNAL_KEY_PREFIXES
            ):
                val = secrets.token_hex(32)
                env[key] = val
                auto_secrets[key] = val
        if auto_secrets:
            try:
                set_app_secrets(app_id, auto_secrets)
            except Exception:
                pass
        _replace_placeholder_internal_secrets(app_id, env, decrypted)

        if (permissions.ai_bridge_mode or "none").strip().lower() != "none":
            bridge_token = issue_app_ai_token(app_id)
            default_model = os.environ.get("CHAT_MODEL_NAME", "Qwen2.5-VL-7B-Instruct-GGUF")
            token_base = f"http://perfient-core-os:5001/api/apps-ai/t/{bridge_token}"
            env["OPENAI_BASE_URL"] = "http://perfient-core-os:5001/api/apps-ai/v1"
            env["OPENAI_API_BASE"] = "http://perfient-core-os:5001/api/apps-ai/v1"
            env["OPENAI_API_BASE_URL"] = "http://perfient-core-os:5001/api/apps-ai/v1"
            env["OPENAI_API_KEY"] = bridge_token
            env["OPENAI_MODEL"] = default_model
            env["LLM_BASE_URL"] = "http://perfient-core-os:5001/api/apps-ai/v1"
            env["LLM_API_KEY"] = bridge_token
            env["GOOGLE_GEMINI_BASE_URL"] = "http://perfient-core-os:5001/api/apps-ai"
            env["GEMINI_API_KEY"] = bridge_token
            env["GOOGLE_API_KEY"] = bridge_token
            env["ANTHROPIC_BASE_URL"] = "http://perfient-core-os:5001/api/apps-ai"
            env["ANTHROPIC_API_KEY"] = bridge_token
            env["OLLAMA_BASE_URL"] = token_base
            env["OLLAMA_HOST"] = token_base
            env["OLLAMA_API_BASE"] = token_base
            env["OPENROUTER_BASE_URL"] = "http://perfient-core-os:5001/api/apps-ai/v1"
            env["OPENROUTER_API_KEY"] = bridge_token
            env["GROQ_BASE_URL"] = "http://perfient-core-os:5001/api/apps-ai/v1"
            env["GROQ_API_KEY"] = bridge_token
            env["PERFIENT_AI_BRIDGE_URL"] = "http://perfient-core-os:5001/api/apps-ai/v1"
            env["PERFIENT_AI_BRIDGE_TOKEN"] = bridge_token
        return env

    def _build_storage_volumes(
        self,
        app_id: str,
        permissions: AppPermissions,
        data_root: Path | None = None,
        client: Any = None,
    ) -> dict[str, dict[str, str]]:
        """Build kernel-enforced private (/app-data) and shared (/perfient-storage/shared/*) bind mounts."""
        from core.apps.storage_api import (
            ALL_SHARED_GRANT,
            parse_os_folder_grant,
            parse_shared_folder_grant,
            resolve_shared_storage_root,
            resolve_storage_root,
        )

        root = (data_root or resolve_storage_root()).resolve()
        private_dir = (root / "app-data" / app_id).resolve()
        private_dir.mkdir(parents=True, exist_ok=True)
        in_docker = os.path.exists("/.dockerenv")
        private_source: str | None = str(private_dir)
        if in_docker and data_root is None:
            translated = self._translate_to_host_bind_path(client, private_dir)
            private_source = translated or f"perfient_app_data_{app_id.replace('-', '_')}"

        volumes: dict[str, dict[str, str]] = {
            private_source: {"bind": "/app-data", "mode": "rw"},
        }

        folder_modes: dict[str, str] = {}
        for item in permissions.storage.read or []:
            folder, _custom_target = parse_shared_folder_grant(item)
            if folder:
                folder_modes[folder] = "ro"
        for item in permissions.storage.write or []:
            folder, _custom_target = parse_shared_folder_grant(item)
            if folder:
                folder_modes[folder] = "rw"

        shared_root = resolve_shared_storage_root(data_root=data_root)
        root_mode = folder_modes.pop(ALL_SHARED_GRANT, None)
        if root_mode:
            shared_root.mkdir(parents=True, exist_ok=True)
            root_mount_src = str(shared_root)
            if in_docker and data_root is None:
                translated_root = self._translate_to_host_bind_path(client, shared_root)
                root_mount_src = translated_root or ""
            if root_mount_src:
                volumes[root_mount_src] = {
                    "bind": "/perfient-storage/shared",
                    "mode": root_mode,
                }

        for folder, mode in sorted(folder_modes.items()):
            if root_mode == "rw" or (root_mode == "ro" and mode == "ro"):
                continue
            host_shared = (shared_root / folder).resolve()
            if not host_shared.is_relative_to(shared_root):
                continue
            host_shared.mkdir(parents=True, exist_ok=True)
            mount_src = str(host_shared)
            if in_docker and data_root is None:
                translated_shared = self._translate_to_host_bind_path(client, host_shared)
                if not translated_shared:
                    continue
                mount_src = translated_shared
            volumes[mount_src] = {
                "bind": f"/perfient-storage/shared/{folder}",
                "mode": mode,
            }

        os_modes: dict[str, str] = {}
        for item in permissions.storage.read or []:
            os_path, os_target = parse_os_folder_grant(item)
            if os_path and not os_target:
                os_modes[os_path] = "ro"
        for item in permissions.storage.write or []:
            os_path, os_target = parse_os_folder_grant(item)
            if os_path and not os_target:
                os_modes[os_path] = "rw"

        env_os_root = os.environ.get("PERFIENT_OS_BROWSE_ROOT", "").strip()
        has_host_os = bool(env_os_root) or os.path.isdir("/host-root")
        os_root_mode = os_modes.pop("/", None)
        if os_root_mode and has_host_os:
            host_os_root = str(Path(env_os_root).resolve()) if env_os_root else "/"
            volumes[host_os_root] = {
                "bind": "/perfient-storage/os",
                "mode": os_root_mode,
            }

        for os_path, mode in sorted(os_modes.items()):
            if os_root_mode and has_host_os and (os_root_mode == "rw" or (os_root_mode == "ro" and mode == "ro")):
                continue
            host_os_src = (
                str((Path(env_os_root).resolve() / os_path.lstrip("/")).resolve())
                if env_os_root
                else os_path
            )
            volumes[host_os_src] = {
                "bind": f"/perfient-storage/os{os_path}",
                "mode": mode,
            }
        return volumes

    def _build_container_adapter_mounts(
        self,
        app_id: str,
        permissions: AppPermissions,
        app_dir: Path | None = None,
        data_root: Path | None = None,
        client: Any = None,
    ) -> list[dict[str, Any]]:
        """Build custom source:target mounts and auto-detected app storage mounts (e.g. /srv)."""
        from core.apps.storage_api import (
            ALL_SHARED_GRANT,
            parse_os_folder_grant,
            parse_shared_folder_grant,
            resolve_shared_storage_root,
        )

        shared_root = resolve_shared_storage_root(data_root=data_root)
        in_docker = os.path.exists("/.dockerenv")

        explicit_targets: dict[str, tuple[str, str]] = {}
        root_grant_mode: str | None = None

        for mode_label, entries in (("ro", permissions.storage.read or []), ("rw", permissions.storage.write or [])):
            for item in entries:
                grant, custom_target = parse_shared_folder_grant(item)
                if not grant:
                    continue
                if grant == ALL_SHARED_GRANT and not custom_target:
                    root_grant_mode = mode_label
                if custom_target:
                    explicit_targets[custom_target] = (grant, mode_label)

        if root_grant_mode and app_dir is not None:
            for auto_target in detect_container_storage_targets(app_dir):
                if auto_target not in explicit_targets:
                    explicit_targets[auto_target] = (ALL_SHARED_GRANT, root_grant_mode)

        mounts: list[dict[str, Any]] = []
        for target, (grant, mode_label) in sorted(explicit_targets.items()):
            host_path = shared_root if grant == ALL_SHARED_GRANT else (shared_root / grant).resolve()
            if grant != ALL_SHARED_GRANT and not host_path.is_relative_to(shared_root):
                continue
            host_path.mkdir(parents=True, exist_ok=True)
            if in_docker and data_root is None:
                spec = self._resolve_host_mount_spec(client, host_path)
                if not spec:
                    continue
                source_val, mount_type = spec
            else:
                source_val, mount_type = str(host_path), "bind"
            mounts.append(
                {
                    "source": source_val,
                    "target": target,
                    "mode": mode_label,
                    "type": mount_type,
                }
            )

        os_explicit_targets: dict[str, tuple[str, str]] = {}
        for mode_label, entries in (("ro", permissions.storage.read or []), ("rw", permissions.storage.write or [])):
            for item in entries:
                os_path, custom_target = parse_os_folder_grant(item)
                if os_path and custom_target and os_path != "/":
                    os_explicit_targets[custom_target] = (os_path, mode_label)

        env_os_root = os.environ.get("PERFIENT_OS_BROWSE_ROOT", "").strip()
        for target, (os_path, mode_label) in sorted(os_explicit_targets.items()):
            if target in explicit_targets:
                continue
            host_src = (
                str((Path(env_os_root).resolve() / os_path.lstrip("/")).resolve())
                if env_os_root
                else os_path
            )
            mounts.append(
                {
                    "source": host_src,
                    "target": target,
                    "mode": mode_label,
                    "type": "bind",
                }
            )
        return mounts

    def _consume_docker_event_stream(self, app_id: str, stream_iter: Any, *, prefix: str) -> None:
        """Consume Docker build/pull decode=True stream events, updating live step progress & logs."""
        started_at = time.monotonic()
        last_push = 0.0
        step_current: int | None = None
        step_total: int | None = None
        step_label = ""
        last_layer_id = ""
        log_lines: deque[str] = deque(maxlen=40)
        raw_events: list[dict[str, Any]] = []

        for chunk in stream_iter:
            if not isinstance(chunk, dict):
                continue
            raw_events.append(chunk)
            if len(raw_events) > 80:
                del raw_events[0]

            err = chunk.get("error") or (chunk.get("errorDetail") or {}).get("message")
            if err:
                err_msg = str(err).strip()
                log_lines.append(err_msg)
                exc = RuntimeError(err_msg)
                setattr(exc, "build_log", raw_events)
                raise exc

            force_update = False
            if chunk.get("stream"):
                for raw_ln in str(chunk["stream"]).splitlines():
                    clean = raw_ln.strip()
                    if not clean:
                        continue
                    last_layer_id = ""
                    m = _BUILD_STEP_RE.match(clean)
                    if m:
                        step_current = int(m.group(1))
                        step_total = int(m.group(2))
                        step_label = m.group(3).strip()
                        force_update = True
                    log_lines.append(clean)
            elif chunk.get("status"):
                layer_id = str(chunk.get("id") or "").strip()
                st_text = str(chunk.get("status") or "").strip()
                prog_text = str(chunk.get("progress") or "").strip()
                status_line = " ".join(p for p in (layer_id, st_text, prog_text) if p)
                if status_line:
                    if layer_id and layer_id == last_layer_id and log_lines:
                        log_lines[-1] = status_line
                    else:
                        log_lines.append(status_line)
                        last_layer_id = layer_id

            now = time.monotonic()
            if force_update or (now - last_push) >= 0.4:
                elapsed = int(now - started_at)
                pct = min(99, max(1, int(step_current * 100 / step_total))) if step_current and step_total else None
                if step_current and step_total:
                    detail = f"{prefix} — Step {step_current}/{step_total}: {step_label[:120]}"
                elif log_lines:
                    detail = f"{prefix} — {log_lines[-1][:120]}"
                else:
                    detail = f"{prefix}…"
                self.set_runtime_state(
                    app_id,
                    "building",
                    detail,
                    {
                        "progress": {
                            "step": step_current,
                            "total": step_total,
                            "percent": pct,
                            "elapsed_seconds": elapsed,
                        },
                        "logs_tail": "\n".join(list(log_lines)[-25:]),
                    },
                )
                last_push = now

        if log_lines:
            elapsed = int(time.monotonic() - started_at)
            pct = min(99, max(1, int(step_current * 100 / step_total))) if step_current and step_total else None
            if step_current and step_total:
                detail = f"{prefix} — Step {step_current}/{step_total}: {step_label[:120]}"
            else:
                detail = f"{prefix} — {log_lines[-1][:120]}"
            self.set_runtime_state(
                app_id,
                "building",
                detail,
                {
                    "progress": {
                        "step": step_current,
                        "total": step_total,
                        "percent": pct,
                        "elapsed_seconds": elapsed,
                    },
                    "logs_tail": "\n".join(list(log_lines)[-25:]),
                },
            )

    def _build_image_with_progress(
        self,
        client: Any,
        app_id: str,
        tar_bytes: bytes,
        tag: str,
        *,
        label: str = "",
    ) -> None:
        """Build a container image while streaming real-time Step N/M progress and logs."""
        buildargs = _resolve_docker_platform_buildargs(client)
        if not (hasattr(client, "api") and hasattr(client.api, "build")):
            client.images.build(
                fileobj=io.BytesIO(tar_bytes),
                custom_context=True,
                tag=tag,
                rm=True,
                buildargs=buildargs,
            )
            return

        prefix = label or f"Building container image '{tag}'"
        stream_iter = client.api.build(
            fileobj=io.BytesIO(tar_bytes),
            custom_context=True,
            tag=tag,
            rm=True,
            buildargs=buildargs,
            decode=True,
        )
        self._consume_docker_event_stream(app_id, stream_iter, prefix=prefix)

    def _pull_image_with_progress(self, client: Any, app_id: str, image_name: str, svc_name: str) -> None:
        """Pull a container image while streaming real-time layer download progress."""
        prefix = f"Pulling image '{image_name}' for {svc_name}"
        self.set_runtime_state(app_id, "building", f"{prefix}…")
        if hasattr(client, "api") and hasattr(client.api, "pull"):
            stream_iter = client.api.pull(image_name, stream=True, decode=True)
            self._consume_docker_event_stream(app_id, stream_iter, prefix=prefix)
        else:
            client.images.pull(image_name)

    def build_and_start_container(
        self,
        app_id: str,
        app_dir: Path,
        manifest: AppManifest,
        permissions: AppPermissions,
        extra_env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Build hardened container image for app_id and start it on isolated or egress network."""
        dockerfile_text, port = generate_dockerfile(app_dir, manifest.archetype)
        with self._lock:
            self._app_ports[app_id] = port
        self.set_runtime_state(app_id, "building", f"Preparing container image {self.image_tag(app_id)}…")

        try:
            client = self._get_docker_client(timeout=600)
        except Exception as exc:
            logger.info("Docker unavailable; container runtime deferred for '%s': %s", app_id, exc)
            self.set_runtime_state(app_id, "docker_offline", f"Docker daemon unreachable: {exc}")
            return {"ok": False, "status": "docker_offline", "port": port, "error": str(exc)}

        cname = self.container_name(app_id)
        tag = self.image_tag(app_id)
        try:
            self.set_runtime_state(app_id, "building", f"Building container image '{tag}'…")
            tar_bytes = _build_context_tar(app_dir, dockerfile_text)
            self._build_image_with_progress(client, app_id, tar_bytes, tag)

            try:
                old = client.containers.get(cname)
                old.remove(force=True)
            except Exception:
                pass

            net_name = self._ensure_network(client, bool(permissions.network.outbound))
            env = self._compose_container_env(app_id, port, permissions)
            if extra_env:
                env.update(extra_env)

            volumes = self._build_storage_volumes(app_id, permissions, client=client)
            existing_binds = {cfg.get("bind") for cfg in volumes.values()}
            adapter_mounts = self._build_container_adapter_mounts(
                app_id, permissions, app_dir=app_dir, client=client
            )
            docker_mounts = []
            if adapter_mounts:
                from docker.types import Mount as DockerMount  # type: ignore

                for m in adapter_mounts:
                    if m["target"] in existing_binds:
                        continue
                    docker_mounts.append(
                        DockerMount(
                            target=m["target"],
                            source=m["source"],
                            type=m["type"],
                            read_only=(m["mode"] == "ro"),
                        )
                    )
                    existing_binds.add(m["target"])

            self.set_runtime_state(app_id, "starting", f"Starting container '{cname}'…")
            run_kwargs: dict[str, Any] = {
                "name": cname,
                "detach": True,
                "network": net_name,
                "environment": env,
                "volumes": volumes,
                "cap_drop": ["NET_RAW", "SYS_ADMIN", "SYS_PTRACE", "MKNOD"],
                "security_opt": ["no-new-privileges:true"],
                "mem_limit": "1g",
                "nano_cpus": 1_000_000_000,
                "pids_limit": 256,
                "restart_policy": {"Name": "no"},
                "labels": {
                    "perfient.managed": "true",
                    "perfient.app_id": app_id,
                    "perfient.trust_tier": "isolated_container",
                    "perfient.primary_service": "true",
                },
            }
            if docker_mounts:
                run_kwargs["mounts"] = docker_mounts
            client.containers.run(tag, **run_kwargs)
            self.record_app_traffic(app_id)
            self.set_runtime_state(app_id, "running", f"Container '{cname}' running on port {port}.")
            return {"ok": True, "status": "running", "container": cname, "port": port, "network": net_name}
        except Exception as exc:
            logger.warning("Failed to build/start container for app '%s': %s", app_id, exc)
            logs_tail = _extract_build_error_tail(exc)
            self.set_runtime_state(
                app_id,
                "error",
                str(exc),
                {"logs_tail": logs_tail} if logs_tail else None,
            )
            return {"ok": False, "status": "error", "port": port, "error": str(exc)}
        finally:
            try:
                client.close()
            except Exception:
                pass

    def _connect_container_to_network(self, client, net, container, alias: str) -> None:
        try:
            net.connect(container, aliases=[alias])
        except Exception:
            try:
                net.connect(container)
            except Exception:
                pass

    def _wait_for_companion_ready(self, container, svc_name: str, timeout: float = 45.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            container.reload()
            if container.status in {"exited", "dead"}:
                exit_code = ((container.attrs.get("State") or {}).get("ExitCode", 1))
                if container.status == "exited" and exit_code == 0:
                    return
                logs = ""
                try:
                    logs = container.logs(tail=30).decode("utf-8", errors="replace")
                except Exception:
                    pass
                raise RuntimeError(f"Service '{svc_name}' exited with code {exit_code}.\n{logs[-1500:]}")
            if container.status == "running":
                health = ((container.attrs.get("State") or {}).get("Health") or {}).get("Status")
                if not health or health == "healthy":
                    return
            time.sleep(0.5)

    def start_compose_app(
        self,
        app_id: str,
        app_dir: Path,
        compose_file: Path,
        manifest: AppManifest,
        permissions: AppPermissions,
        extra_env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Orchestrate multi-service docker-compose apps purely through Python Docker SDK."""
        from core.apps.secrets_store import get_app_secrets_decrypted, set_app_secrets

        raw_text = compose_file.read_text(encoding="utf-8", errors="ignore")
        base_env = get_app_secrets_decrypted(app_id, include_reserved=False)
        if extra_env:
            base_env.update(extra_env)

        merged_env, auto_generated, missing_required = resolve_compose_env_vars(raw_text, base_env)
        if auto_generated:
            try:
                set_app_secrets(app_id, auto_generated)
            except Exception as exc:
                logger.debug("Could not persist auto-generated compose secrets for '%s': %s", app_id, exc)

        if missing_required:
            detail = (
                f"Missing required environment secrets: {', '.join(missing_required)}. "
                "Configure them in App Security Policy -> Encrypted Environment Secrets."
            )
            self.set_runtime_state(app_id, "missing_env", detail, {"missing_env": missing_required})
            return {"ok": False, "status": "missing_env", "port": self.get_app_port(app_id, 3000), "missing_env": missing_required, "error": detail}

        try:
            compose_doc = yaml.safe_load(raw_text) or {}
            raw_services = compose_doc.get("services") or {}
            if not isinstance(raw_services, dict) or not raw_services:
                raise ValueError(f"Compose file '{compose_file.name}' defines no services.")
            active_services = _filter_active_compose_services(raw_services)
            if not active_services:
                raise ValueError(f"Compose file '{compose_file.name}' defines no default active services.")
            services = interpolate_compose_value(active_services, merged_env)
            primary_svc, port = select_primary_compose_service(services)
            ordered = topo_sort_compose_services(services)
        except Exception as exc:
            self.set_runtime_state(app_id, "error", str(exc))
            return {"ok": False, "status": "error", "port": self.get_app_port(app_id, 3000), "error": str(exc)}

        with self._lock:
            self._app_ports[app_id] = port

        try:
            client = self._get_docker_client(timeout=600)
        except Exception as exc:
            self.set_runtime_state(app_id, "docker_offline", f"Docker daemon unreachable: {exc}")
            return {"ok": False, "status": "docker_offline", "port": port, "error": str(exc)}

        net_name = f"perfient-app-net-{app_id}"
        try:
            try:
                net = client.networks.get(net_name)
            except Exception:
                net = client.networks.create(net_name, driver="bridge", internal=not bool(permissions.network.outbound))

            self_container = self._get_self_container(client)
            if self_container is not None:
                try:
                    self_container.reload()
                    attached = ((self_container.attrs.get("NetworkSettings") or {}).get("Networks") or {})
                    if net_name not in attached:
                        net.connect(self_container)
                except Exception:
                    pass

            for svc_name in ordered:
                svc = services.get(svc_name) or {}
                is_primary = svc_name == primary_svc
                cname = self.container_name(app_id) if is_primary else f"{self.container_name(app_id)}_{svc_name}"

                try:
                    old = client.containers.get(cname)
                    old.remove(force=True)
                except Exception:
                    pass

                image_name = str(svc.get("image") or "").strip()
                build_cfg = svc.get("build")
                if image_name:
                    try:
                        client.images.get(image_name)
                    except Exception:
                        self._pull_image_with_progress(client, app_id, image_name, svc_name)
                elif build_cfg:
                    build_ctx = compose_file.parent
                    df_path = None
                    if isinstance(build_cfg, dict):
                        ctx_rel = str(build_cfg.get("context") or ".").strip()
                        build_ctx = (compose_file.parent / ctx_rel).resolve()
                        if not build_ctx.is_relative_to(app_dir.resolve()):
                            raise ValueError(f"Compose build context escapes app directory: {ctx_rel}")
                        if build_cfg.get("dockerfile"):
                            df_path = (build_ctx / str(build_cfg["dockerfile"])).resolve()
                    image_name = f"perfient-app-{app_id}-{svc_name}:local".lower()
                    self.set_runtime_state(app_id, "building", f"Building image '{image_name}' for {svc_name}…")
                    df_text = df_path.read_text(encoding="utf-8", errors="ignore") if df_path and df_path.is_file() else ""
                    tar_bytes = _build_context_tar(build_ctx, df_text)
                    self._build_image_with_progress(
                        client,
                        app_id,
                        tar_bytes,
                        image_name,
                        label=f"Building image '{image_name}' for {svc_name}",
                    )
                else:
                    raise ValueError(f"Service '{svc_name}' specifies neither 'image' nor 'build'.")

                env_file_vars = _parse_compose_env_files(svc.get("env_file"), compose_file.parent, app_dir)
                svc_env = _parse_compose_env_map(svc.get("environment"))
                persisted_secrets = get_app_secrets_decrypted(app_id, include_reserved=False)
                if is_primary:
                    platform_env = self._compose_container_env(app_id, port, permissions)
                    merged_svc_env = {**platform_env, **env_file_vars, **svc_env, **persisted_secrets}
                    # Always preserve Perfient AI bridge env vars
                    for bk in (
                        "OPENAI_BASE_URL",
                        "OPENAI_API_BASE",
                        "OPENAI_API_BASE_URL",
                        "OPENAI_API_KEY",
                        "OPENAI_MODEL",
                        "LLM_BASE_URL",
                        "LLM_API_KEY",
                        "GOOGLE_GEMINI_BASE_URL",
                        "GEMINI_API_KEY",
                        "GOOGLE_API_KEY",
                        "ANTHROPIC_BASE_URL",
                        "ANTHROPIC_API_KEY",
                        "OLLAMA_BASE_URL",
                        "OLLAMA_HOST",
                        "OLLAMA_API_BASE",
                        "OPENROUTER_BASE_URL",
                        "OPENROUTER_API_KEY",
                        "GROQ_BASE_URL",
                        "GROQ_API_KEY",
                        "PERFIENT_AI_BRIDGE_URL",
                        "PERFIENT_AI_BRIDGE_TOKEN",
                    ):
                        if bk in platform_env:
                            merged_svc_env[bk] = platform_env[bk]
                else:
                    merged_svc_env = {**env_file_vars, **svc_env}
                _replace_placeholder_internal_secrets(app_id, merged_svc_env, persisted_secrets)

                volumes: dict[str, dict[str, str]] = {}
                for v_entry in svc.get("volumes") or []:
                    v_str = str(v_entry).strip()
                    parts = v_str.split(":")
                    if len(parts) >= 2:
                        src_part, dest_part = parts[0], parts[1]
                        v_mode = parts[2] if len(parts) >= 3 else "rw"
                        if src_part.startswith("./") or src_part.startswith(".\\"):
                            local_sub = (compose_file.parent / src_part).resolve()
                            if not local_sub.is_relative_to(app_dir.resolve()):
                                continue
                            local_sub.mkdir(parents=True, exist_ok=True)
                            src_resolved = self._translate_to_host_bind_path(client, local_sub)
                            if src_resolved:
                                volumes[src_resolved] = {"bind": dest_part, "mode": v_mode}
                        elif not src_part.startswith("/"):
                            ns_vol = f"perfient_app_{app_id.replace('-', '_')}_{re.sub(r'[^a-zA-Z0-9_]', '_', src_part)}"
                            volumes[ns_vol] = {"bind": dest_part, "mode": v_mode}

                docker_mounts = []
                if is_primary:
                    existing_binds = {cfg.get("bind") for cfg in volumes.values()}
                    for k_vol, v_cfg in self._build_storage_volumes(app_id, permissions, client=client).items():
                        if v_cfg.get("bind") not in existing_binds:
                            volumes[k_vol] = v_cfg
                            existing_binds.add(v_cfg.get("bind"))
                    adapter_mounts = self._build_container_adapter_mounts(
                        app_id, permissions, app_dir=app_dir, client=client
                    )
                    if adapter_mounts:
                        from docker.types import Mount as DockerMount  # type: ignore

                        for m in adapter_mounts:
                            if m["target"] in existing_binds:
                                continue
                            docker_mounts.append(
                                DockerMount(
                                    target=m["target"],
                                    source=m["source"],
                                    type=m["type"],
                                    read_only=(m["mode"] == "ro"),
                                )
                            )
                            existing_binds.add(m["target"])

                self.set_runtime_state(app_id, "starting", f"Starting service '{svc_name}'…")
                cap_drop = ["NET_RAW", "SYS_ADMIN", "SYS_PTRACE", "MKNOD"]
                create_kwargs: dict[str, Any] = {
                    "image": image_name,
                    "name": cname,
                    "detach": True,
                    "environment": merged_svc_env,
                    "volumes": volumes or None,
                    "cap_drop": cap_drop,
                    "security_opt": ["no-new-privileges:true"],
                    "mem_limit": "1g",
                    "pids_limit": 256,
                    "restart_policy": {"Name": "no"},
                    "labels": {
                        "perfient.managed": "true",
                        "perfient.app_id": app_id,
                        "perfient.trust_tier": "isolated_container",
                        "perfient.compose_service": svc_name,
                        "perfient.primary_service": "true" if is_primary else "false",
                    },
                }
                if docker_mounts:
                    create_kwargs["mounts"] = docker_mounts
                if svc.get("command"):
                    create_kwargs["command"] = svc["command"]
                if svc.get("entrypoint"):
                    create_kwargs["entrypoint"] = svc["entrypoint"]
                if svc.get("user") is not None:
                    create_kwargs["user"] = str(svc["user"])
                hc_cfg = _parse_compose_healthcheck(svc.get("healthcheck"))
                if hc_cfg:
                    create_kwargs["healthcheck"] = hc_cfg

                container = client.containers.create(**create_kwargs)
                self._connect_container_to_network(client, net, container, svc_name)
                container.start()

                if not is_primary:
                    self._wait_for_companion_ready(container, svc_name, timeout=45.0)

            self.record_app_traffic(app_id)
            self.set_runtime_state(app_id, "running", f"Running ({len(ordered)} service(s))")
            return {
                "ok": True,
                "status": "running",
                "container": self.container_name(app_id),
                "port": port,
                "network": net_name,
                "services": ordered,
            }
        except Exception as exc:
            logger.warning("Failed to orchestrate compose app '%s': %s", app_id, exc)
            logs_tail = _extract_build_error_tail(exc)
            self.set_runtime_state(
                app_id,
                "error",
                str(exc),
                {"logs_tail": logs_tail} if logs_tail else None,
            )
            return {"ok": False, "status": "error", "port": port, "error": str(exc)}
        finally:
            try:
                client.close()
            except Exception:
                pass

    def build_and_start_app(
        self,
        app_id: str,
        app_dir: Path,
        manifest: AppManifest,
        permissions: AppPermissions,
        extra_env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Dispatch compose apps via native Docker SDK orchestrator or single-container builder."""
        compose_file = find_compose_file(app_dir)
        if compose_file:
            return self.start_compose_app(app_id, app_dir, compose_file, manifest, permissions, extra_env=extra_env)
        return self.build_and_start_container(app_id, app_dir, manifest, permissions, extra_env=extra_env)

    def start_app_async(
        self,
        app_id: str,
        app_dir: Path,
        manifest: AppManifest,
        permissions: AppPermissions,
        extra_env: dict[str, str] | None = None,
    ) -> bool:
        """Start container/compose app build & startup asynchronously without duplicate launches."""
        with self._lock:
            if app_id in self._active_builds:
                return False
            self._active_builds.add(app_id)
        self.set_runtime_state(app_id, "starting", "Initializing container runtime…")

        def _worker():
            try:
                self.build_and_start_app(app_id, app_dir, manifest, permissions, extra_env=extra_env)
            finally:
                with self._lock:
                    self._active_builds.discard(app_id)

        threading.Thread(target=_worker, daemon=True, name=f"perfient-app-start-{app_id}").start()
        return True

    def _resolve_app_port(self, app_id: str, default: int = 8000) -> int:
        with self._lock:
            cached = self._app_ports.get(app_id)
        if cached:
            return cached
        try:
            from core.apps.manager import app_manager

            app_info = app_manager.get_app(app_id)
            if app_info and app_info.path:
                app_dir = Path(app_info.path)
                cf = find_compose_file(app_dir)
                if cf and cf.is_file():
                    doc = yaml.safe_load(cf.read_text(encoding="utf-8", errors="ignore")) or {}
                    svcs = doc.get("services") or {}
                    if isinstance(svcs, dict) and svcs:
                        _, p = select_primary_compose_service(svcs)
                        with self._lock:
                            self._app_ports[app_id] = p
                        return p
                _, p = generate_dockerfile(app_dir, str(app_info.manifest.archetype or "node_fullstack"))
                with self._lock:
                    self._app_ports[app_id] = p
                return p
        except Exception:
            pass
        return default

    def _list_app_containers(self, client, app_id: str) -> list[Any]:
        seen: dict[str, Any] = {}
        try:
            for c in client.containers.list(all=True, filters={"label": f"perfient.app_id={app_id}"}):
                seen[getattr(c, "name", id(c))] = c
        except Exception:
            pass
        try:
            primary = client.containers.get(self.container_name(app_id))
            seen[getattr(primary, "name", self.container_name(app_id))] = primary
        except Exception:
            pass
        return list(seen.values())

    def stop_container(self, app_id: str) -> bool:
        try:
            client = self._get_docker_client(timeout=20)
        except Exception:
            return False
        stopped_any = False
        try:
            containers = self._list_app_containers(client, app_id)
            # Stop primary first, companions after
            containers.sort(key=lambda c: 0 if getattr(c, "name", "") == self.container_name(app_id) else 1)
            for c in containers:
                try:
                    c.stop(timeout=5)
                    stopped_any = True
                except Exception:
                    pass
            if stopped_any:
                self.set_runtime_state(app_id, "sleeping", "Suspended while idle.")
            return stopped_any
        except Exception:
            return False
        finally:
            try:
                client.close()
            except Exception:
                pass

    def remove_container(self, app_id: str) -> bool:
        with self._lock:
            self._last_activity.pop(app_id, None)
            self._app_ports.pop(app_id, None)
            self._runtime_states.pop(app_id, None)
            self._active_builds.discard(app_id)
        try:
            client = self._get_docker_client(timeout=20)
        except Exception:
            return False
        removed_any = False
        try:
            for c in self._list_app_containers(client, app_id):
                try:
                    c.remove(force=True)
                    removed_any = True
                except Exception:
                    pass
            try:
                net = client.networks.get(f"perfient-app-net-{app_id}")
                net.remove()
            except Exception:
                pass
            return removed_any
        except Exception:
            return False
        finally:
            try:
                client.close()
            except Exception:
                pass

    def get_runtime_status(self, app_id: str) -> dict[str, Any]:
        port = self._resolve_app_port(app_id, 8000)
        with self._lock:
            building = app_id in self._active_builds
            tracked = dict(self._runtime_states.get(app_id) or {})
        if building and tracked:
            return {"app_id": app_id, "port": port, **tracked}

        try:
            client = self._get_docker_client(timeout=5)
        except Exception as exc:
            detail = tracked.get("detail") or f"Docker daemon unreachable: {exc}"
            return {"app_id": app_id, "status": "docker_offline", "detail": detail, "port": port}
        try:
            c = client.containers.get(self.container_name(app_id))
            c.reload()
            if c.status == "running":
                return {
                    "app_id": app_id,
                    "status": "running",
                    "docker_status": c.status,
                    "detail": tracked.get("detail") or "Container running.",
                    "port": port,
                }
            state_info = (c.attrs or {}).get("State") or {}
            exit_code = state_info.get("ExitCode", 0)
            if c.status in {"exited", "dead"} and exit_code not in (0, None):
                logs_tail = ""
                try:
                    logs_tail = c.logs(tail=30).decode("utf-8", errors="replace").strip()
                except Exception:
                    pass
                return {
                    "app_id": app_id,
                    "status": "crashed",
                    "docker_status": c.status,
                    "exit_code": exit_code,
                    "detail": f"Container exited unexpectedly with code {exit_code}.",
                    "logs_tail": logs_tail,
                    "port": port,
                }
            return {
                "app_id": app_id,
                "status": "sleeping",
                "docker_status": c.status,
                "detail": "Container suspended while idle.",
                "port": port,
            }
        except Exception:
            if tracked:
                return {"app_id": app_id, "port": port, **tracked}
            return {
                "app_id": app_id,
                "status": "not_created",
                "detail": "Container has not been created yet.",
                "port": port,
            }
        finally:
            try:
                client.close()
            except Exception:
                pass

    def ensure_container_awake(self, app_id: str, wait_seconds: float = 15.0) -> tuple[bool, int]:
        """Wake a sleeping container on demand (or trigger build/start) before proxying HTTP traffic."""
        port = self._resolve_app_port(app_id, 8000)
        with self._lock:
            is_building = app_id in self._active_builds
            tracked = dict(self._runtime_states.get(app_id) or {})

        if is_building:
            return False, port

        try:
            client = self._get_docker_client(timeout=15)
        except Exception as exc:
            self.set_runtime_state(app_id, "docker_offline", f"Docker daemon unreachable: {exc}")
            return False, port

        try:
            try:
                c = client.containers.get(self.container_name(app_id))
            except Exception:
                # Primary container doesn't exist yet -> launch async build/start once unless already failed/missing_env
                if tracked.get("status") not in {"error", "missing_env", "crashed"}:
                    try:
                        from core.apps.manager import app_manager

                        app_info = app_manager.get_app(app_id)
                        if app_info and app_info.path:
                            self.start_app_async(
                                app_id,
                                Path(app_info.path),
                                app_info.manifest,
                                app_info.permissions,
                            )
                    except Exception:
                        pass
                return False, port

            c.reload()
            if c.status != "running":
                state_info = (c.attrs or {}).get("State") or {}
                exit_code = state_info.get("ExitCode", 0)
                if c.status in {"exited", "dead"} and exit_code not in (0, None) and tracked.get("status") != "waking":
                    logs_tail = ""
                    try:
                        logs_tail = c.logs(tail=30).decode("utf-8", errors="replace").strip()
                    except Exception:
                        pass
                    self.set_runtime_state(
                        app_id,
                        "crashed",
                        f"Container exited unexpectedly with code {exit_code}.",
                        {"logs_tail": logs_tail},
                    )
                    return False, port

                self.set_runtime_state(app_id, "waking", "PerfientOS suspended this app to save RAM while idle. Starting container now.")
                # Start companion containers (e.g. db) before primary container
                for other in self._list_app_containers(client, app_id):
                    if getattr(other, "name", "") != self.container_name(app_id):
                        try:
                            other.reload()
                            if other.status != "running":
                                other.start()
                        except Exception:
                            pass
                c.start()
                deadline = time.monotonic() + wait_seconds
                while time.monotonic() < deadline:
                    time.sleep(0.4)
                    c.reload()
                    if c.status == "running":
                        break
            if c.status == "running":
                self.record_app_traffic(app_id)
                self.set_runtime_state(app_id, "running", f"Container running on port {port}.")
                return True, port
            return False, port
        except Exception as exc:
            self.set_runtime_state(app_id, "error", str(exc))
            return False, port
        finally:
            try:
                client.close()
            except Exception:
                pass

    def reap_idle_containers(self, now: float | None = None, idle_seconds: float | None = None) -> list[str]:
        """Stop managed app containers that exceeded idle timeout (scale-to-zero)."""
        cutoff = self.IDLE_SLEEP_SECONDS if idle_seconds is None else float(idle_seconds)
        current = time.monotonic() if now is None else float(now)

        with self._lock:
            stale_ids = [aid for aid, ts in self._last_activity.items() if (current - ts) >= cutoff]

        if not stale_ids:
            return []

        slept: list[str] = []
        try:
            client = self._get_docker_client(timeout=20)
        except Exception:
            return []

        try:
            for aid in stale_ids:
                try:
                    c = client.containers.get(self.container_name(aid))
                    c.reload()
                    if c.status == "running":
                        c.stop(timeout=5)
                        slept.append(aid)
                        logger.info("Scale-to-zero put idle app container '%s' to sleep.", aid)
                        try:
                            for other in self._list_app_containers(client, aid):
                                if other is not c and getattr(other, "name", "") != self.container_name(aid):
                                    other.reload()
                                    if other.status == "running":
                                        other.stop(timeout=5)
                        except Exception:
                            pass
                except Exception:
                    pass
        finally:
            try:
                client.close()
            except Exception:
                pass
        return slept

    def start_idle_reaper(self) -> None:
        if self._reaper_started:
            return
        self._reaper_started = True

        def _loop():
            while True:
                try:
                    self.reap_idle_containers()
                except Exception as exc:
                    logger.debug("App idle reaper check error: %s", exc)
                time.sleep(60)

        threading.Thread(target=_loop, daemon=True, name="perfient-app-idle-reaper").start()


container_app_runner = ContainerAppRunner()
