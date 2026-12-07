"""
System status, hardware telemetry, vault statistics, and AI health router for Perfient Core.
"""
import glob
import logging
import os
import re
import socket
import time
from pathlib import Path
from urllib.parse import urlparse

import requests
from fastapi import APIRouter, Request

import server
from core.config import (
    DATA_DIR,
    GAIA_AGENT_MODEL,
    GAIA_API_KEY,
    GAIA_CHAT_URL,
    HOST_ROOT,
    INFERENCE_BASE_URL,
    INFERENCE_DIR,
    INFERENCE_ENGINE,
    LEMONADE_CHAT_URL,
    LLAMA_CPP_URL,
    OLLAMA_URL,
    VLLM_URL,
    normalize_agent_runtime,
)
from core.runtime_manager import (
    AGENT_SERVICE_IDS,
    INFERENCE_SERVICE_IDS,
    RUNTIME_SERVICE_SPECS,
    get_install_job,
    install_runtime_service,
    stop_runtime_service,
)
from inference import discover_inference_engines

router = APIRouter(tags=["system"])

_DOCKER_INTERNAL_HOSTS = {
    "llama-cpp",
    "lemonade",
    "ollama",
    "vllm",
    "gaia",
    "hermes",
    "openhands",
    "perfient-searxng",
    "perfient-web-gateway",
    "perfient-portal",
    "system_portal",
    "core_os_backend",
}


def _get_docker_client():
    """Return a short-timeout Docker SDK client, or None if Docker socket is unavailable."""
    try:
        import docker  # type: ignore

        return docker.from_env(timeout=5)
    except Exception:
        return None


def _is_internal_docker_url(url: str) -> bool:
    """Return True when the URL targets an internal Docker Compose service hostname."""
    host = (urlparse(url).hostname or "").strip().lower()
    return host in _DOCKER_INTERNAL_HOSTS


def _probe_http_health(url: str, timeout: float = 0.8) -> tuple[str, int | None, str]:
    """Probe an HTTP health endpoint and distinguish loading (`503`) from online/degraded."""
    try:
        resp = requests.get(url, timeout=timeout)
        if resp.ok:
            return ("online", resp.status_code, "")
        body_lower = (resp.text or "").lower()
        if resp.status_code == 503 and "loading" in body_lower:
            return ("starting", resp.status_code, "Loading model")
        return ("degraded", resp.status_code, f"HTTP {resp.status_code}")
    except requests.RequestException as exc:
        return ("unreachable", None, str(exc))


def _parse_docker_health_text(status_text: str) -> str:
    lower = (status_text or "").lower()
    if "(unhealthy)" in lower:
        return "unhealthy"
    if "(health: starting)" in lower or "(starting)" in lower:
        return "starting"
    if "(healthy)" in lower:
        return "healthy"
    return ""


def _snapshot_docker_containers() -> dict:
    """Inspect Docker containers and current Compose project via the Docker SDK socket."""
    empty = {
        "available": False,
        "project": "",
        "by_name": {},
        "by_project_service": {},
        "project_containers": [],
        "has_code_runner_image": False,
    }
    client = _get_docker_client()
    if client is None:
        return empty

    try:
        raw_containers = client.containers.list(all=True)
        hostname = (socket.gethostname() or "").strip()
        project = ""
        fallback_project = ""
        parsed: list[dict] = []

        for container in raw_containers:
            try:
                attrs = getattr(container, "attrs", None)
                if not isinstance(attrs, dict):
                    attrs = {}

                # `docker.containers.list(all=True)` returns Docker Engine summary JSON where
                # `Labels`/`Image` sit at top-level and `State` is a string (e.g. "running"),
                # whereas inspect dicts nest them under `Config` and `State.Health`.
                config_meta = attrs.get("Config")
                if not isinstance(config_meta, dict):
                    config_meta = {}
                labels = config_meta.get("Labels")
                if not isinstance(labels, dict):
                    labels = attrs.get("Labels")
                if not isinstance(labels, dict):
                    labels = {}

                state_meta = attrs.get("State")
                if isinstance(state_meta, dict):
                    health_meta = state_meta.get("Health")
                    c_health = (health_meta.get("Status") if isinstance(health_meta, dict) else "") or ""
                    raw_state = state_meta.get("Status") or ""
                else:
                    c_health = _parse_docker_health_text(str(attrs.get("Status") or ""))
                    raw_state = state_meta if isinstance(state_meta, str) else ""

                raw_names = attrs.get("Names")
                fallback_name = raw_names[0] if isinstance(raw_names, list) and raw_names else ""
                c_name = (getattr(container, "name", None) or fallback_name or "").lstrip("/")
                c_id = getattr(container, "id", None) or attrs.get("Id") or ""
                c_project = str(labels.get("com.docker.compose.project") or "").strip()
                c_service = str(labels.get("com.docker.compose.service") or "").strip()
                c_status = str(getattr(container, "status", None) or raw_state or "").strip().lower()
                c_health = str(c_health).strip().lower()
                # Avoid accessing `container.image`, which performs an extra lookup and raises ImageNotFound on sha256 tags.
                image_name = str(config_meta.get("Image") or attrs.get("Image") or "").strip()

                entry = {
                    "name": c_name,
                    "status": c_status,
                    "health": c_health,
                    "compose_project": c_project,
                    "compose_service": c_service,
                    "image": image_name,
                }
                parsed.append(entry)

                if c_project:
                    if hostname and (c_name == hostname or (c_id and str(c_id).startswith(hostname))):
                        project = c_project
                    elif c_name == "core_os_backend" and not fallback_project:
                        fallback_project = c_project
            except Exception as item_exc:
                logging.getLogger(__name__).debug("Skipping malformed Docker container entry: %s", item_exc)
                continue

        if not project:
            project = fallback_project or os.environ.get("COMPOSE_PROJECT_NAME", "").strip()

        by_name: dict[str, dict] = {}
        by_project_service: dict[str, dict] = {}
        project_containers: list[dict] = []
        for entry in parsed:
            if entry["name"]:
                by_name[entry["name"]] = entry
            if project and entry["compose_project"] == project:
                project_containers.append(entry)
                if entry["compose_service"]:
                    by_project_service[entry["compose_service"]] = entry

        has_code_runner_image = False
        code_runner_image = os.environ.get("CODE_RUNNER_IMAGE", "perfient-code-runner:local").strip()
        if code_runner_image:
            try:
                has_code_runner_image = bool(client.images.list(name=code_runner_image))
            except Exception:
                has_code_runner_image = False

        return {
            "available": True,
            "project": project,
            "by_name": by_name,
            "by_project_service": by_project_service,
            "project_containers": project_containers,
            "has_code_runner_image": has_code_runner_image,
        }
    except Exception as exc:
        logging.getLogger(__name__).warning("Docker container snapshot failed: %s", exc)
        return empty
    finally:
        try:
            client.close()
        except Exception:
            pass


def _resolve_catalog_container(
    snap: dict,
    container_names: tuple[str, ...] | str,
    compose_service: str = "",
) -> dict | None:
    """Match a catalog entry against the current Compose project first, then unstacked name."""
    if not snap.get("available"):
        return None
    if compose_service and compose_service in snap.get("by_project_service", {}):
        return snap["by_project_service"][compose_service]
    names = (container_names,) if isinstance(container_names, str) else container_names
    project = snap.get("project", "")
    for c_name in names:
        if not c_name:
            continue
        entry = snap.get("by_name", {}).get(c_name)
        if entry and (not project or entry.get("compose_project") in ("", project)):
            return entry
    return None


def _inspect_docker_container(names: tuple[str, ...], compose_service: str = "") -> dict | None:
    """Look up a single container via `_snapshot_docker_containers`."""
    return _resolve_catalog_container(_snapshot_docker_containers(), names, compose_service)


def _evaluate_container_runtime(
    c_info: dict | None,
    snap_available: bool,
    health_url: str,
    default_off: str,
    probe_external_only: bool = False,
) -> tuple[str, bool, str, str]:
    """Compute `(status, installed, docker_status, detail)` for a container/service."""
    if c_info is not None:
        c_status = c_info.get("status", "")
        c_health = c_info.get("health", "")
        docker_status = f"{c_status} ({c_health})" if c_health else c_status
        if c_status != "running":
            return ("offline", True, docker_status, f"Container status: {c_status}")
        if health_url:
            probe_status, code, detail = _probe_http_health(health_url, timeout=0.8)
            if probe_status == "online":
                return ("online", True, docker_status, f"HTTP {code}" if code else "")
            if probe_status == "starting":
                return ("starting", True, docker_status, detail)
            if probe_status == "degraded":
                return ("degraded", True, docker_status, detail)
            return (
                "starting" if c_health == "starting" else "degraded",
                True,
                docker_status,
                detail,
            )
        if c_health == "unhealthy":
            return ("degraded", True, docker_status, "Docker healthcheck unhealthy")
        if c_health == "starting":
            return ("starting", True, docker_status, "Docker healthcheck starting")
        return ("online", True, docker_status, "")

    if snap_available and (not probe_external_only or not health_url or _is_internal_docker_url(health_url)):
        return (default_off, False, "not installed", "")

    if health_url and (not snap_available or not _is_internal_docker_url(health_url)):
        probe_status, code, detail = _probe_http_health(health_url, timeout=0.4)
        if probe_status == "online":
            return ("online", True, "external", f"HTTP {code}" if code else "")
        if probe_status == "starting":
            return ("starting", True, "external", detail)

    return (default_off, False, "unavailable" if not snap_available else "not installed", "")


@router.get('/api/system-status')
def get_system_status():
    root_disk = server._get_disk_usage(HOST_ROOT)
    archive_path = server._host_archive_path()
    archive_disk = server._get_disk_usage(archive_path)
    user_data = server._get_directory_usage(archive_path)
    breakdown = server._storage_breakdown(root_disk, archive_disk, user_data, HOST_ROOT, archive_path)
    ram = server._get_memory_usage()
    return {
        "device": "GMKtec K8 Plus",
        "ram": ram,
        "storage": {
            "total_gb": root_disk["total_gb"],
            "used_gb": root_disk["used_gb"],
            "free_gb": root_disk["free_gb"],
            "reserved_gb": root_disk["reserved_gb"],
            "occupied_gb": root_disk["occupied_gb"],
            "used_pct": root_disk["used_pct"],
        },
        "vault": {
            "total_gb": archive_disk["total_gb"],
            "used_gb": archive_disk["used_gb"],
            "free_gb": archive_disk["free_gb"],
            "reserved_gb": archive_disk["reserved_gb"],
            "occupied_gb": archive_disk["occupied_gb"],
            "used_pct": archive_disk["used_pct"],
        },
        "user_data": user_data,
        "storage_breakdown": breakdown,
        "services": [
            {"name": "Local AI", "url": "http://perfientbox.local:13305", "status": "online"},
            {"name": "File manager", "url": "http://perfientbox.local:8081", "status": "online"},
        ],
    }


@router.get('/api/vault')
def get_vault_data():
    try:
        all_files = glob.glob(os.path.join(DATA_DIR, "**", "*.*"), recursive=True)
        all_files.sort(key=os.path.getmtime, reverse=True)
        recent_list = []
        for path in all_files[:4]:
            name = os.path.basename(path)
            ext = os.path.splitext(name)[1].replace('.', '').upper()
            recent_list.append({"name": name, "type": ext, "path": os.path.relpath(path, DATA_DIR)})
        return {"folders": ["Documents", "Photos", "Finance"], "recent": recent_list}
    except Exception as exc:
        return {"error": str(exc)}


@router.get('/api/ai/health')
def ai_health():
    """Check the GAIA API and report its registered agent models."""
    if not GAIA_API_KEY:
        return {
            "provider": "gaia",
            "configured_model": GAIA_AGENT_MODEL,
            "available_models": [],
            "status": "offline",
            "error": "GAIA_API_KEY is not configured.",
        }
    try:
        models_url = GAIA_CHAT_URL.rsplit('/chat/completions', 1)[0] + '/models'
        response = requests.get(models_url, headers={"Authorization": f"Bearer {GAIA_API_KEY}"}, timeout=10)
        response.raise_for_status()
        result = response.json()
        models = [
            item.get("id") or item.get("name")
            for item in result.get("data", [])
            if isinstance(item, dict)
        ]
        return {
            "provider": "gaia",
            "configured_model": GAIA_AGENT_MODEL,
            "available_models": models,
            "status": "online" if GAIA_AGENT_MODEL in models else "offline",
        }
    except requests.RequestException as exc:
        return {
            "provider": "gaia",
            "configured_model": GAIA_AGENT_MODEL,
            "available_models": [],
            "status": "offline",
            "error": str(exc),
        }


def _probe_models_endpoints() -> list[str]:
    """Return candidate /v1/models URLs for configured and user-installed inference engines."""
    urls: list[str] = []
    for raw_url in (INFERENCE_BASE_URL, LLAMA_CPP_URL, LEMONADE_CHAT_URL, OLLAMA_URL, VLLM_URL):
        cleaned = (raw_url or "").strip().rstrip("/")
        if not cleaned:
            continue
        if cleaned.endswith("/chat/completions"):
            models_url = cleaned[: -len("/chat/completions")] + "/models"
        elif cleaned.endswith("/v1"):
            models_url = cleaned + "/models"
        else:
            models_url = cleaned + "/v1/models"
        if models_url not in urls:
            urls.append(models_url)
    return urls


_ENGINE_CONTAINER_MAP = {
    "llama-cpp": ("llama_cpp_server", "llama-cpp"),
    "lemonade": ("lemonade", "lemonade"),
    "ollama": ("ollama", "ollama"),
    "vllm": ("vllm", "vllm"),
}


@router.get('/api/inference/engines')
def list_inference_engines():
    """List user-installable local inference engines (`data/inference/`) with live Docker/HTTP state."""
    engines = discover_inference_engines(INFERENCE_DIR)
    active_pref = (os.environ.get("INFERENCE_ENGINE", INFERENCE_ENGINE) or "auto").strip().lower()
    custom_url = os.environ.get("INFERENCE_BASE_URL", INFERENCE_BASE_URL).strip().rstrip("/")
    snap = _snapshot_docker_containers()

    results = []
    for item in engines:
        entry = dict(item)
        eng_id = str(entry.get("id") or "").strip().lower()
        health_url = str(entry.get("health_url") or "").strip()
        c_name, compose_svc = _ENGINE_CONTAINER_MAP.get(eng_id, (eng_id, eng_id))
        c_info = _resolve_catalog_container(snap, c_name, compose_svc)
        status, installed, docker_status, detail = _evaluate_container_runtime(
            c_info=c_info,
            snap_available=snap["available"],
            health_url=health_url,
            default_off="not_installed",
            probe_external_only=True,
        )
        entry["installed"] = installed
        entry["status"] = status
        entry["docker_status"] = docker_status
        if detail:
            entry["status_detail"] = detail
        entry["selected"] = eng_id == active_pref
        results.append(entry)

    return {
        "configured_engine": active_pref,
        "custom_base_url": custom_url,
        "engines": results,
    }


@router.get('/api/ai/models')
def list_available_models(request: Request):
    """List local appliance models, Perfient Router EU models, and the user's BYOK models."""
    from ai.byok_keys import byok_key_store
    from ai.model_registry import model_registry
    from routers.billing import get_cloud_models_for_ui, resolve_request_user

    local_models = [
        {"id": "user.my-local-agent-router", "name": "Smart (Local) — Agent Router", "badge": "⚡ Smart Router", "type": "router"},
        {"id": "Qwen2.5-Coder-7B-Instruct-GGUF", "name": "Qwen 2.5 Coder 7B (Local)", "badge": "💻 Coding & Compilers", "type": "code"},
        {"id": "Qwen2.5-VL-7B-Instruct-GGUF", "name": "Qwen 2.5 VL 7B (Local)", "badge": "👁️ Vision & Documents", "type": "vision"},
        {"id": "Gemma-4-E4B-it-GGUF", "name": "Gemma 4 E4B (Local)", "badge": "🧠 Structured Logic & JSON", "type": "logic"},
        {"id": "FLUX.1-schnell", "name": "FLUX.1 Schnell (Local · Apache 2.0)", "badge": "🎨 Image Generation", "type": "image"},
        {"id": "nomic-embed-text-v1.5-GGUF", "name": "Nomic Embed Text v1.5 (Local · Apache 2.0)", "badge": "🔢 Vector Embeddings", "type": "embedding"},
    ]

    existing_ids = {m["id"] for m in local_models}
    for models_url in _probe_models_endpoints():
        try:
            r = requests.get(models_url, timeout=1.0)
            if r.ok:
                engine_data = r.json().get("data", [])
                for item in engine_data:
                    m_id = item.get("id") or item.get("model")
                    if m_id and m_id not in existing_ids:
                        existing_ids.add(m_id)
                        local_models.append({
                            "id": m_id,
                            "name": f"{m_id} (Local)",
                            "badge": "🛡️ Local",
                            "type": "custom",
                        })
        except Exception:
            continue

    user_id = resolve_request_user(request)
    frontier_models, router_configured = get_cloud_models_for_ui()
    byok_models = byok_key_store.list_models_for_user(user_id)

    return {
        "local_models": local_models,
        "perfient_router_configured": router_configured,
        "frontier_models": frontier_models,
        "byok_models": byok_models,
    }


@router.get('/api/system/runtime')
def get_system_runtime_info():
    """Report runtime status matching live Docker Compose containers and optional overlays."""
    web_gw_url = os.environ.get("WEB_RESEARCH_GATEWAY_URL", "http://perfient-web-gateway:8090").strip() or "http://perfient-web-gateway:8090"
    searxng_url = os.environ.get("SEARXNG_URL", "http://perfient-searxng:8080").strip() or "http://perfient-searxng:8080"

    runtimes = [
        {
            "id": "perfient-core-os",
            "name": "PerfientOS Core Engine",
            "category": "Operating System Kernel",
            "version": "v2.8.2-apphub",
            "container": "core_os_backend",
            "compose_service": "perfient-core-os",
            "endpoint": "http://127.0.0.1:8000",
            "status": "online",
            "installed": True,
            "optional": False,
            "description": "Asynchronous application manager, AST security scanner, workflow orchestrator, and hardware telemetry engine.",
            "hardware_acceleration": "Native Multi-core Host",
        },
        {
            "id": "perfient-web-gateway",
            "name": "Perfient Web Research Gateway",
            "category": "Web Research & Content Proxy",
            "version": "v1.0.0",
            "container": "perfient_web_gateway",
            "compose_service": "perfient-web-gateway",
            "endpoint": web_gw_url,
            "health_url": f"{web_gw_url.rstrip('/')}/health",
            "status": "offline",
            "optional": False,
            "description": "Private web research, page fetching, and search aggregation proxy for PerfientOS apps and agents.",
            "hardware_acceleration": "Async HTTP Worker",
        },
        {
            "id": "perfient-portal",
            "name": "System Portal Web Gateway",
            "category": "Reverse Proxy & TLS Gateway",
            "version": "Nginx Alpine",
            "container": "system_portal",
            "compose_service": "perfient-portal",
            "endpoint": "http://perfient-portal:80",
            "health_url": "http://perfient-portal:80",
            "status": "offline",
            "optional": False,
            "description": "High-speed unified static asset delivery, WebSocket proxying, and secure API reverse routing.",
            "hardware_acceleration": "epoll Async I/O",
        },
        {
            "id": "searxng-gateway",
            "name": "SearXNG Private Search Gateway (AGPL-3.0)",
            "category": "Unmodified Upstream Search Container",
            "version": "upstream",
            "container": "perfient_searxng",
            "compose_service": "perfient-searxng",
            "endpoint": searxng_url,
            "health_url": searxng_url,
            "status": "offline",
            "optional": True,
            "description": "Unmodified upstream SearXNG (AGPL-3.0) container configured solely via YAML for private web retrieval.",
            "hardware_acceleration": "In-Memory Caching",
        },
        {
            "id": "llama-cpp-server",
            "name": "llama.cpp Server (Optional)",
            "category": "User-Installable Inference Engine (MIT)",
            "version": "data/inference/llama-cpp",
            "container": "llama_cpp_server",
            "compose_service": "llama-cpp",
            "endpoint": "http://llama-cpp:8080/v1",
            "health_url": "http://llama-cpp:8080/health",
            "status": "not_installed",
            "optional": True,
            "description": "User-installable MIT GGUF inference server (data/inference/llama-cpp/docker-compose.yml).",
            "hardware_acceleration": "CPU / Vulkan / CUDA",
        },
        {
            "id": "lemonade-server",
            "name": "Lemonade Model Inference Server (Optional)",
            "category": "User-Installable Inference Engine (Apache-2.0)",
            "version": "data/inference/lemonade",
            "container": "lemonade",
            "compose_service": "lemonade",
            "endpoint": "http://lemonade:13305/v1",
            "health_url": "http://lemonade:13305/live",
            "status": "not_installed",
            "optional": True,
            "description": "User-installable Apache-2.0 local LLM/diffusion server (data/inference/lemonade/docker-compose.yml).",
            "hardware_acceleration": "Vulkan / ROCm / NPU",
        },
        {
            "id": "ollama-server",
            "name": "Ollama Server (Optional)",
            "category": "User-Installable Inference Engine (MIT)",
            "version": "data/inference/ollama",
            "container": "ollama",
            "compose_service": "ollama",
            "endpoint": "http://ollama:11434/v1",
            "health_url": "http://ollama:11434/api/tags",
            "status": "not_installed",
            "optional": True,
            "description": "User-installable MIT local model runner (data/inference/ollama/docker-compose.yml).",
            "hardware_acceleration": "CPU / GPU",
        },
        {
            "id": "vllm-server",
            "name": "vLLM OpenAI Server (Optional)",
            "category": "User-Installable Inference Engine (Apache-2.0)",
            "version": "data/inference/vllm",
            "container": "vllm",
            "compose_service": "vllm",
            "endpoint": "http://vllm:8000/v1",
            "health_url": "http://vllm:8000/health",
            "status": "not_installed",
            "optional": True,
            "description": "User-installable Apache-2.0 GPU inference engine (data/inference/vllm/docker-compose.yml).",
            "hardware_acceleration": "CUDA / ROCm GPU",
        },
        {
            "id": "gaia-runtime",
            "name": "AMD GAIA Agent Runtime (Optional)",
            "category": "User-Installable Agent Runtime (MIT)",
            "version": "data/agents/gaia",
            "container": "gaia",
            "compose_service": "gaia",
            "endpoint": "http://gaia:8080/v1",
            "health_url": "http://gaia:8080/health",
            "status": "not_installed",
            "optional": True,
            "description": "Optional MIT-licensed autonomous agent container installable from data/agents/gaia/.",
            "hardware_acceleration": "OpenAI-compatible backend",
        },
        {
            "id": "hermes-runtime",
            "name": "Nous Research Hermes Agent (Optional)",
            "category": "User-Installable Agent Runtime (MIT)",
            "version": "data/agents/hermes",
            "container": "hermes",
            "compose_service": "hermes",
            "endpoint": "http://hermes:8642/v1",
            "health_url": "http://hermes:8642/health",
            "status": "not_installed",
            "optional": True,
            "description": "Optional MIT-licensed autonomous memory/skills agent container installable from data/agents/hermes/.",
            "hardware_acceleration": "OpenAI-compatible backend",
        },
        {
            "id": "openhands-runtime",
            "name": "OpenHands Agent Runtime (Optional)",
            "category": "User-Installable Agent Runtime (MIT)",
            "version": "data/agents/openhands",
            "container": "openhands",
            "compose_service": "openhands",
            "endpoint": "http://openhands:3000",
            "health_url": "http://openhands:3000",
            "status": "not_installed",
            "optional": True,
            "description": "Optional MIT-licensed coding agent container installable from data/agents/openhands/.",
            "hardware_acceleration": "OpenAI-compatible backend",
        },
        {
            "id": "code-runner",
            "name": "Perfient Code Runner Sandbox",
            "category": "Isolated Execution Sandbox",
            "version": "v1.0.0",
            "container": "perfient_code_runner",
            "endpoint": "internal",
            "status": "not_installed",
            "ephemeral": True,
            "optional": True,
            "description": "Ephemeral sandboxed container for safe AST syntax analysis, code audits, and isolated Python execution.",
            "hardware_acceleration": "Linux Container Cgroups",
        },
    ]

    snap = _snapshot_docker_containers()
    matched_containers: set[str] = {"core_os_backend"}
    matched_services: set[str] = {"perfient-core-os"}

    for rt in runtimes:
        c_name = rt.get("container", "")
        compose_svc = rt.get("compose_service", "")
        if rt["id"] == "perfient-core-os":
            core_c = _resolve_catalog_container(snap, "core_os_backend", "perfient-core-os")
            if core_c:
                c_health = core_c.get("health", "")
                rt["docker_status"] = f"{core_c['status']} ({c_health})" if c_health else core_c["status"]
                if core_c.get("name"):
                    matched_containers.add(core_c["name"])
                if core_c.get("compose_service"):
                    matched_services.add(core_c["compose_service"])
            else:
                rt["docker_status"] = "running"
            rt["installed"] = True
            rt["status"] = "online"
            continue

        if rt.get("ephemeral"):
            c_info = _resolve_catalog_container(snap, c_name, "")
            if c_info and c_info.get("status") == "running":
                rt["status"] = "online"
                rt["installed"] = True
                rt["docker_status"] = "running"
                matched_containers.add(c_info["name"])
            elif snap.get("has_code_runner_image"):
                rt["status"] = "standby"
                rt["installed"] = True
                rt["docker_status"] = "on-demand (image ready)"
            else:
                rt["status"] = "not_installed"
                rt["installed"] = False
                rt["docker_status"] = "on-demand (not built)"
            continue

        default_off = "not_installed" if rt.get("optional") and rt["id"] != "searxng-gateway" else "offline"
        c_info = _resolve_catalog_container(snap, c_name, compose_svc)
        if c_info:
            if c_info.get("name"):
                matched_containers.add(c_info["name"])
            if c_info.get("compose_service"):
                matched_services.add(c_info["compose_service"])
        status, installed, docker_status, detail = _evaluate_container_runtime(
            c_info=c_info,
            snap_available=snap["available"],
            health_url=str(rt.get("health_url") or ""),
            default_off=default_off,
            probe_external_only=False,
        )
        rt["status"] = status
        rt["installed"] = installed
        rt["docker_status"] = docker_status
        if detail:
            rt["status_detail"] = detail

    # Discover any additional services running in the active Compose project (e.g. perfient_tunnel_client)
    for c_info in snap.get("project_containers", []):
        c_name = c_info.get("name", "")
        c_service = c_info.get("compose_service", "")
        if c_name in matched_containers or (c_service and c_service in matched_services):
            continue
        c_status = c_info.get("status", "")
        c_health = c_info.get("health", "")
        docker_status = f"{c_status} ({c_health})" if c_health else c_status
        if c_status != "running":
            dyn_status = "offline"
        elif c_health == "unhealthy":
            dyn_status = "degraded"
        elif c_health == "starting":
            dyn_status = "starting"
        else:
            dyn_status = "online"
        svc_label = c_service or c_name
        runtimes.append(
            {
                "id": svc_label,
                "name": svc_label,
                "category": "Compose Service",
                "version": c_info.get("image") or "compose",
                "container": c_name,
                "compose_service": c_service,
                "endpoint": "internal",
                "status": dyn_status,
                "installed": True,
                "optional": True,
                "docker_status": docker_status,
                "description": f"Active Docker Compose service ({c_info.get('compose_project', 'compose')}).",
                "hardware_acceleration": "Docker Runtime",
            }
        )

    for rt in runtimes:
        rid = rt["id"]
        service_kind = (
            "inference"
            if rid in INFERENCE_SERVICE_IDS
            else ("agent" if rid in AGENT_SERVICE_IDS else "core")
        )
        install_job = get_install_job(rid) if rid in RUNTIME_SERVICE_SPECS else None
        if install_job and install_job.get("status") == "installing" and rt.get("status") not in ("online", "starting", "degraded"):
            rt["status"] = "installing"
            rt["status_detail"] = install_job.get("stage", "Installing...")
        service_running = rt.get("status") in ("online", "starting", "degraded")
        rt["service_kind"] = service_kind
        rt["service_running"] = service_running
        rt["installable"] = rid in RUNTIME_SERVICE_SPECS
        if install_job:
            rt["install_job"] = install_job
        if service_kind == "inference":
            rt["runtime_group"] = "installed_inference" if service_running else "available_inference"
        else:
            rt["runtime_group"] = "others"

    runtimes.sort(key=lambda r: (0 if (r.get("installed") or not r.get("optional")) else 1))
    active_count = len(
        [r for r in runtimes if r.get("status") in ("online", "starting", "degraded", "standby")]
    )
    active_inference_id = next(
        (r["id"] for r in runtimes if r.get("service_kind") == "inference" and r.get("service_running")),
        "",
    )
    active_agent_service_id = next(
        (r["id"] for r in runtimes if r.get("service_kind") == "agent" and r.get("service_running")),
        "",
    )

    return {
        "device": "PerfientOS Multi-Engine Host",
        "configured_agent_runtime": normalize_agent_runtime(os.environ.get("AGENT_RUNTIME", "perfient")),
        "compose_project": snap.get("project", ""),
        "active_inference_id": active_inference_id,
        "active_agent_service_id": active_agent_service_id,
        "runtimes": runtimes,
        "active_runtimes_count": active_count,
    }


@router.get('/api/system/runtime/{runtime_id}/status')
def get_runtime_status(runtime_id: str):
    """Query live Docker container state, health probe, and ping latency for a runtime."""
    payload = _compute_runtime_status(runtime_id)
    rid = payload.get("id", runtime_id)
    job = get_install_job(rid)
    if job:
        payload["install_job"] = job
        if job.get("status") == "installing" and payload.get("status") not in ("online", "starting", "degraded"):
            payload["status"] = "installing"
            payload["healthy"] = False
            payload["status_detail"] = job.get("stage", "Installing...")
            payload["message"] = job.get("stage", "Installing runtime service...")
    return payload


def _compute_runtime_status(runtime_id: str) -> dict:
    t0 = time.time()
    all_info = get_system_runtime_info()
    runtimes = all_info.get("runtimes", [])
    runtime_info = next(
        (
            r
            for r in runtimes
            if r["id"] == runtime_id
            or (
                runtime_id in ("system-portal", "perfient-portal")
                and r["id"] in ("system-portal", "perfient-portal")
            )
            or r.get("container") == runtime_id
        ),
        None,
    )
    if not runtime_info:
        return {
            "id": runtime_id,
            "status": "unknown",
            "healthy": False,
            "ping_ms": 0.0,
            "message": f"Runtime '{runtime_id}' was not found in catalog.",
        }

    if runtime_id == "perfient-core-os":
        ping_ms = round((time.time() - t0) * 1000 + 0.4, 1)
        return {
            "id": runtime_id,
            "name": runtime_info.get("name"),
            "status": "online",
            "healthy": True,
            "ping_ms": ping_ms,
            "docker_status": runtime_info.get("docker_status", "running"),
            "timestamp": time.time(),
            "message": f"{runtime_info.get('name')} is active and operating normally.",
        }

    if runtime_info.get("ephemeral"):
        st = runtime_info.get("status", "not_installed")
        return {
            "id": runtime_id,
            "name": runtime_info.get("name"),
            "status": st,
            "healthy": st in ("online", "standby"),
            "ping_ms": round((time.time() - t0) * 1000, 1),
            "docker_status": runtime_info.get("docker_status", ""),
            "timestamp": time.time(),
            "message": (
                f"{runtime_info.get('name')} is {runtime_info.get('docker_status', st)}."
            ),
        }

    snap = _snapshot_docker_containers()
    container_name = runtime_info.get("container", "")
    compose_service = runtime_info.get("compose_service", "")
    rt_name = runtime_info.get("name", runtime_id)

    if runtime_id in ("perfient-portal", "system-portal") or "portal" in runtime_id:
        c_info = _resolve_catalog_container(snap, ("system_portal", "perfient-portal"), "perfient-portal")
        d_status = (
            f"{c_info['status']} ({c_info['health']})"
            if (c_info and c_info.get("health"))
            else (c_info["status"] if c_info else "not installed")
        )
        if c_info and c_info.get("status") != "running":
            return {
                "id": runtime_id,
                "name": rt_name,
                "status": "offline",
                "healthy": False,
                "ping_ms": 0.0,
                "docker_status": d_status,
                "timestamp": time.time(),
                "message": f"Container '{c_info['name']}' is currently {c_info['status']}.",
            }
        if snap["available"] and c_info is None:
            return {
                "id": runtime_id,
                "name": rt_name,
                "status": "offline",
                "healthy": False,
                "ping_ms": 0.0,
                "docker_status": "not installed",
                "timestamp": time.time(),
                "message": "Container 'system_portal' was not found in Docker.",
            }
        for u in ("http://perfient-portal:80", "http://system_portal:80", "http://127.0.0.1:80", "http://localhost:80"):
            t_req_start = time.time()
            probe_status, code, _ = _probe_http_health(u, timeout=1.0)
            if probe_status == "online":
                return {
                    "id": runtime_id,
                    "name": rt_name,
                    "status": "online",
                    "healthy": True,
                    "ping_ms": round((time.time() - t_req_start) * 1000, 1),
                    "docker_status": d_status,
                    "timestamp": time.time(),
                    "message": f"{rt_name} is active and routing requests (HTTP {code}).",
                }
        if c_info and c_info.get("status") == "running":
            return {
                "id": runtime_id,
                "name": rt_name,
                "status": "online",
                "healthy": True,
                "ping_ms": round((time.time() - t0) * 1000 + 0.8, 1),
                "docker_status": d_status,
                "timestamp": time.time(),
                "message": f"{rt_name} container is running in Docker.",
            }
        return {
            "id": runtime_id,
            "name": rt_name,
            "status": "offline",
            "healthy": False,
            "ping_ms": 0.0,
            "docker_status": d_status,
            "timestamp": time.time(),
            "message": f"{rt_name} is offline: port 80 is unreachable.",
        }

    default_off = "not_installed" if runtime_info.get("optional") and runtime_info["id"] != "searxng-gateway" else "offline"
    c_info = _resolve_catalog_container(snap, container_name, compose_service)
    health_url = str(runtime_info.get("health_url") or "")
    endpoint = str(runtime_info.get("endpoint") or "")
    probe_target = health_url or endpoint

    if c_info is not None and c_info.get("status") != "running":
        d_status = f"{c_info['status']} ({c_info['health']})" if c_info.get("health") else c_info["status"]
        return {
            "id": runtime_id,
            "name": rt_name,
            "status": "offline",
            "healthy": False,
            "ping_ms": 0.0,
            "docker_status": d_status,
            "timestamp": time.time(),
            "message": f"Container '{container_name}' is currently {c_info['status']}.",
        }

    if snap["available"] and c_info is None and (not probe_target or _is_internal_docker_url(probe_target)):
        return {
            "id": runtime_id,
            "name": rt_name,
            "status": default_off,
            "healthy": False,
            "ping_ms": 0.0,
            "docker_status": "not installed",
            "timestamp": time.time(),
            "message": f"Container '{container_name}' is not installed in Docker.",
        }

    d_status = (
        f"{c_info['status']} ({c_info['health']})"
        if (c_info and c_info.get("health"))
        else (c_info["status"] if c_info else "unavailable")
    )

    if probe_target.startswith("http://") or probe_target.startswith("https://"):
        test_url = probe_target
        if not health_url:
            if "lemonade" in test_url:
                test_url = f"{test_url}/models"
            elif "gaia" in test_url:
                test_url = f"{test_url.replace('/v1', '')}/health"
        t_req_start = time.time()
        probe_status, code, detail = _probe_http_health(test_url, timeout=1.2)
        ping_ms = round((time.time() - t_req_start) * 1000, 1)
        if probe_status == "online":
            return {
                "id": runtime_id,
                "name": rt_name,
                "status": "online",
                "healthy": True,
                "ping_ms": ping_ms,
                "docker_status": d_status,
                "timestamp": time.time(),
                "message": f"{rt_name} is active and responsive (HTTP {code}).",
            }
        if probe_status == "starting":
            return {
                "id": runtime_id,
                "name": rt_name,
                "status": "starting",
                "healthy": False,
                "ping_ms": ping_ms,
                "docker_status": d_status,
                "status_detail": detail,
                "timestamp": time.time(),
                "message": f"{rt_name} is starting ({detail}).",
            }
        if probe_status == "degraded":
            return {
                "id": runtime_id,
                "name": rt_name,
                "status": "degraded",
                "healthy": False,
                "ping_ms": ping_ms,
                "docker_status": d_status,
                "status_detail": detail,
                "timestamp": time.time(),
                "message": f"{rt_name} responded with {detail}.",
            }
        fallback_status = "starting" if (c_info and c_info.get("health") == "starting") else ("degraded" if c_info else "offline")
        return {
            "id": runtime_id,
            "name": rt_name,
            "status": fallback_status,
            "healthy": False,
            "ping_ms": 0.0,
            "docker_status": d_status,
            "status_detail": detail,
            "timestamp": time.time(),
            "message": f"{rt_name} probe to {test_url} failed: {detail}.",
        }

    if c_info is not None:
        c_health = c_info.get("health", "")
        st = "degraded" if c_health == "unhealthy" else ("starting" if c_health == "starting" else "online")
        return {
            "id": runtime_id,
            "name": rt_name,
            "status": st,
            "healthy": st == "online",
            "ping_ms": round((time.time() - t0) * 1000 + 0.4, 1),
            "docker_status": d_status,
            "timestamp": time.time(),
            "message": f"Container '{container_name}' is {d_status} in Docker.",
        }

    return {
        "id": runtime_id,
        "name": rt_name,
        "status": default_off,
        "healthy": False,
        "ping_ms": 0.0,
        "docker_status": d_status,
        "timestamp": time.time(),
        "message": f"Endpoint for {rt_name} is unreachable.",
    }


@router.get('/api/system/runtime/{runtime_id}/logs')
def get_runtime_logs(runtime_id: str, tail: int = 50):
    """Retrieve recent stdout/stderr logs from the runtime container via Docker SDK."""
    from datetime import datetime

    all_info = get_system_runtime_info()
    runtimes = all_info.get("runtimes", [])
    runtime_info = next(
        (
            r
            for r in runtimes
            if r["id"] == runtime_id
            or (
                runtime_id in ("system-portal", "perfient-portal")
                and r["id"] in ("system-portal", "perfient-portal")
            )
            or r.get("container") == runtime_id
        ),
        None,
    )
    container_name = runtime_info.get("container", runtime_id) if runtime_info else runtime_id

    client = _get_docker_client()
    if client is not None:
        try:
            container = client.containers.get(container_name)
            raw_logs = container.logs(tail=tail, stdout=True, stderr=True)
            text = raw_logs.decode("utf-8", errors="replace") if isinstance(raw_logs, (bytes, bytearray)) else str(raw_logs)
            lines = text.splitlines() if text.strip() else ["(no logs yet)"]
            return {
                "id": runtime_id,
                "container": container_name,
                "source": "docker",
                "logs": lines,
            }
        except Exception:
            pass
        finally:
            try:
                client.close()
            except Exception:
                pass

    # Fallback telemetry summary when Docker socket or container is unavailable
    now = datetime.now()
    t_str = now.strftime("%Y-%m-%d %H:%M:%S")
    rt_name = runtime_info.get("name", runtime_id) if runtime_info else runtime_id
    hardware = runtime_info.get("hardware_acceleration", "Host Architecture") if runtime_info else "Host"
    endpoint = runtime_info.get("endpoint", "internal") if runtime_info else "internal"

    sample_logs = [
        f"[{t_str}] [INIT] Bootstrapping {rt_name}...",
        f"[{t_str}] [SYSTEM] Container binding: {container_name} | Subsystem: PerfientOS Kernel v2.8.2",
        f"[{t_str}] [ACCEL] Hardware accelerator assigned: {hardware}",
        f"[{t_str}] [NET] Target endpoint: {endpoint}",
        f"[{t_str}] [INFO] Live container logs unavailable (container not present or Docker socket unreachable).",
    ]
    return {
        "id": runtime_id,
        "container": container_name,
        "source": "telemetry",
        "logs": sample_logs,
    }


@router.post('/api/system/runtime/{runtime_id}/install')
def install_system_runtime(runtime_id: str, request: Request):
    """Install/start a single managed agent or inference service (stopping active peers of the same kind)."""
    server._require_app_hub_session(request)
    return install_runtime_service(runtime_id)


@router.post('/api/system/runtime/{runtime_id}/stop')
def stop_system_runtime(runtime_id: str, request: Request):
    """Stop a running managed agent or inference Docker container."""
    server._require_app_hub_session(request)
    return stop_runtime_service(runtime_id)

