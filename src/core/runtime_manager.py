"""Lifecycle manager for single-active agent and inference Docker services."""

from __future__ import annotations

import logging
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import HTTPException

from core.config import AGENTS_DIR, HOST_ROOT, INFERENCE_BASE_URL, INFERENCE_ENGINE

logger = logging.getLogger(__name__)

_RUNTIME_SWITCH_LOCK = threading.Lock()
_INSTALL_JOBS_LOCK = threading.Lock()
_RUNTIME_INSTALL_JOBS: dict[str, dict[str, Any]] = {}

INFERENCE_SERVICE_IDS: tuple[str, ...] = (
    "llama-cpp-server",
    "lemonade-server",
    "ollama-server",
    "vllm-server",
)

AGENT_SERVICE_IDS: tuple[str, ...] = (
    "gaia-runtime",
    "hermes-runtime",
    "openhands-runtime",
)

RUNTIME_SERVICE_SPECS: dict[str, dict[str, Any]] = {
    "llama-cpp-server": {
        "id": "llama-cpp-server",
        "name": "llama.cpp Server (Optional)",
        "service_kind": "inference",
        "engine_id": "llama-cpp",
        "container": "llama_cpp_server",
        "compose_service": "llama-cpp",
        "compose_file": "data/inference/llama-cpp/docker-compose.yml",
        "image": "ghcr.io/ggml-org/llama.cpp:server",
        "v1_url": "http://llama-cpp:8080/v1",
        "health_url": "http://llama-cpp:8080/health",
        "internal_port": 8080,
        "host_port_env": "LLAMA_CPP_HOST_PORT",
        "default_host_port": 8082,
        "volumes": [{"name": "llama-cpp-models", "bind": "/models", "mode": "rw"}],
    },
    "lemonade-server": {
        "id": "lemonade-server",
        "name": "Lemonade Model Inference Server (Optional)",
        "service_kind": "inference",
        "engine_id": "lemonade",
        "container": "lemonade",
        "compose_service": "lemonade",
        "compose_file": "data/inference/lemonade/docker-compose.yml",
        "image": "ghcr.io/lemonade-sdk/lemonade-server:latest",
        "v1_url": "http://lemonade:13305/v1",
        "health_url": "http://lemonade:13305/live",
        "internal_port": 13305,
        "host_port_env": "LEMONADE_HOST_PORT",
        "default_host_port": 13305,
        "volumes": [
            {"name": "lemonade-cache", "bind": "/opt/lemonade/.cache/huggingface", "mode": "rw"},
            {"name": "lemonade-llama", "bind": "/opt/lemonade/llama", "mode": "rw"},
            {"name": "lemonade-data", "bind": "/opt/lemonade/.cache/lemonade", "mode": "rw"},
            {"name": "lemonade-config", "bind": "/opt/lemonade/.config/lemonade", "mode": "rw"},
        ],
    },
    "ollama-server": {
        "id": "ollama-server",
        "name": "Ollama Server (Optional)",
        "service_kind": "inference",
        "engine_id": "ollama",
        "container": "ollama",
        "compose_service": "ollama",
        "compose_file": "data/inference/ollama/docker-compose.yml",
        "image": "ollama/ollama:latest",
        "v1_url": "http://ollama:11434/v1",
        "health_url": "http://ollama:11434/api/tags",
        "internal_port": 11434,
        "host_port_env": "OLLAMA_HOST_PORT",
        "default_host_port": 11434,
        "volumes": [{"name": "ollama-data", "bind": "/root/.ollama", "mode": "rw"}],
    },
    "vllm-server": {
        "id": "vllm-server",
        "name": "vLLM OpenAI Server (Optional)",
        "service_kind": "inference",
        "engine_id": "vllm",
        "container": "vllm",
        "compose_service": "vllm",
        "compose_file": "data/inference/vllm/docker-compose.yml",
        "image": "vllm/vllm-openai:latest",
        "v1_url": "http://vllm:8000/v1",
        "health_url": "http://vllm:8000/health",
        "internal_port": 8000,
        "host_port_env": "VLLM_HOST_PORT",
        "default_host_port": 8000,
        "volumes": [{"name": "vllm-cache", "bind": "/root/.cache/huggingface", "mode": "rw"}],
    },
    "gaia-runtime": {
        "id": "gaia-runtime",
        "name": "AMD GAIA Agent Runtime (Optional)",
        "service_kind": "agent",
        "agent_id": "gaia",
        "container": "gaia",
        "compose_service": "gaia",
        "compose_file": "data/agents/gaia/docker-compose.yml",
        "image": "perfientos-gaia:local",
        "build_subdir": "gaia",
        "health_url": "http://gaia:8080/health",
        "volumes": [
            {"name": "gaia-data", "bind": "/gaia-data", "mode": "rw"},
            {"storage": True, "bind": "/data", "mode": "rw"},
        ],
    },
    "hermes-runtime": {
        "id": "hermes-runtime",
        "name": "Nous Research Hermes Agent (Optional)",
        "service_kind": "agent",
        "agent_id": "hermes",
        "container": "hermes",
        "compose_service": "hermes",
        "compose_file": "data/agents/hermes/docker-compose.yml",
        "image": "nousresearch/hermes-agent:latest",
        "command": ["gateway", "run"],
        "health_url": "http://hermes:8642/health",
        "internal_port": 8642,
        "host_port_env": "HERMES_HOST_PORT",
        "default_host_port": 8642,
        "volumes": [
            {"name": "hermes-data", "bind": "/opt/data", "mode": "rw"},
            {"storage": True, "bind": "/workspace", "mode": "rw"},
        ],
    },
    "openhands-runtime": {
        "id": "openhands-runtime",
        "name": "OpenHands Agent Runtime (Optional)",
        "service_kind": "agent",
        "agent_id": "openhands",
        "container": "openhands",
        "compose_service": "openhands",
        "compose_file": "data/agents/openhands/docker-compose.yml",
        "image": "docker.all-hands.dev/all-hands-ai/openhands:latest",
        "health_url": "http://openhands:3000",
        "internal_port": 3000,
        "host_port_env": "OPENHANDS_HOST_PORT",
        "default_host_port": 3000,
        "volumes": [
            {"name": "openhands-state", "bind": "/.openhands-state", "mode": "rw"},
            {"storage": True, "bind": "/workspace", "mode": "rw"},
        ],
    },
}

_PERFIENT_NATIVE_RUNTIME_ID = "perfient-runtime"
_PERFIENT_NATIVE_SPEC: dict[str, Any] = {
    "id": _PERFIENT_NATIVE_RUNTIME_ID,
    "name": "Perfient Assistant (Native Runtime)",
    "service_kind": "agent",
    "agent_id": "perfient",
    "container": "core_os_backend",
    "compose_service": "perfient-core-os",
    "native": True,
}

_AGENT_ID_TO_RUNTIME_ID: dict[str, str] = {
    spec["agent_id"]: rid
    for rid, spec in RUNTIME_SERVICE_SPECS.items()
    if spec.get("service_kind") == "agent" and spec.get("agent_id")
}


def get_service_spec(runtime_id: str) -> dict[str, Any] | None:
    """Return the managed service spec for `runtime_id` or its short agent/engine ID."""
    key = (runtime_id or "").strip()
    if key in {_PERFIENT_NATIVE_RUNTIME_ID, "perfient", "general", "native"}:
        return _PERFIENT_NATIVE_SPEC
    if key in RUNTIME_SERVICE_SPECS:
        return RUNTIME_SERVICE_SPECS[key]
    if key in _AGENT_ID_TO_RUNTIME_ID:
        return RUNTIME_SERVICE_SPECS[_AGENT_ID_TO_RUNTIME_ID[key]]
    for rid, spec in RUNTIME_SERVICE_SPECS.items():
        if key in {spec.get("container"), spec.get("compose_service"), spec.get("engine_id")}:
            return spec
    return None


def get_install_job(runtime_id: str) -> dict[str, Any] | None:
    """Return a shallow copy of the current/last background install job if present."""
    with _INSTALL_JOBS_LOCK:
        job = _RUNTIME_INSTALL_JOBS.get(runtime_id)
        return dict(job) if job else None


def _set_install_job(runtime_id: str, **fields: Any) -> dict[str, Any]:
    with _INSTALL_JOBS_LOCK:
        prev = dict(_RUNTIME_INSTALL_JOBS.get(runtime_id) or {"id": runtime_id})
        prev.update(fields)
        prev["updated_at"] = time.time()
        _RUNTIME_INSTALL_JOBS[runtime_id] = prev
        return dict(prev)


def _clear_stale_installing_flag(runtime_id: str, live_status: str) -> None:
    with _INSTALL_JOBS_LOCK:
        job = _RUNTIME_INSTALL_JOBS.get(runtime_id)
        if job and job.get("status") == "installing" and live_status in {"online", "starting", "degraded"}:
            job["status"] = "online"
            job["stage"] = "Service running"


def _load_box_settings_safe() -> dict[str, Any]:
    try:
        import server

        return server._load_box_settings()
    except Exception:
        return {}


def _save_box_settings_safe(settings: dict[str, Any]) -> None:
    try:
        import server

        server._save_box_settings(settings)
    except Exception:
        pass


def _resolve_docker_snapshot(snap: dict | None = None) -> dict[str, Any]:
    if snap is not None:
        return snap
    try:
        from routers.system import _snapshot_docker_containers

        return _snapshot_docker_containers()
    except Exception:
        return {
            "available": False,
            "project": "",
            "by_name": {},
            "by_project_service": {},
            "project_containers": [],
            "has_code_runner_image": False,
        }


def _probe_agent_http_fallback(spec: dict[str, Any]) -> dict[str, Any] | None:
    """When Docker socket is unavailable inside a container, probe service HTTP health directly."""
    health_url = str(spec.get("health_url") or "").strip()
    if not health_url or not os.path.exists("/.dockerenv"):
        return None
    try:
        from routers.system import _probe_http_health

        probe_status, _code, _detail = _probe_http_health(health_url, timeout=0.3)
        if probe_status in {"online", "starting", "degraded"}:
            return {
                "status": "running",
                "health": "starting" if probe_status == "starting" else ("unhealthy" if probe_status == "degraded" else "healthy"),
            }
    except Exception:
        pass
    return None


def _detect_running_docker_agent(snap: dict | None = None) -> tuple[str, dict[str, Any] | None]:
    snap_data = _resolve_docker_snapshot(snap)
    for svc_id in AGENT_SERVICE_IDS:
        spec = RUNTIME_SERVICE_SPECS[svc_id]
        c_info = None
        if snap_data.get("available"):
            try:
                from routers.system import _resolve_catalog_container

                c_info = _resolve_catalog_container(snap_data, spec["container"], spec["compose_service"])
            except Exception:
                c_info = snap_data.get("by_name", {}).get(spec["container"])
        elif os.path.exists("/.dockerenv"):
            c_info = _probe_agent_http_fallback(spec)
        if c_info and c_info.get("status") == "running":
            return spec["agent_id"], c_info
    return "", None


def resolve_active_agent_runtime(snap: dict | None = None) -> tuple[str, str]:
    """Return `(active_runtime_id, running_docker_agent_id)` for runtime routing & labels."""
    active_docker_agent, _ = _detect_running_docker_agent(snap)
    if active_docker_agent:
        return active_docker_agent, active_docker_agent
    settings = _load_box_settings_safe()
    raw_runtime = str(settings.get("active_agent_runtime") or os.environ.get("AGENT_RUNTIME", "perfient") or "perfient").strip().lower()
    if raw_runtime in {"native", "none", ""}:
        raw_runtime = "perfient"
    return raw_runtime, ""


def enrich_agent_runtime_fields(agent: dict[str, Any], snap: dict | None = None) -> dict[str, Any]:
    """Return runtime status, service metadata, and UI category for an agent entry."""
    aid = str(agent.get("id") or "").strip().lower()
    runtime_type = str(agent.get("runtime") or "native").strip().lower()
    source_app = agent.get("source_app")
    has_app = bool(source_app)
    service_id = _AGENT_ID_TO_RUNTIME_ID.get(aid, "")
    requires_docker_service = runtime_type == "docker" and not has_app

    fields: dict[str, Any] = {
        "runtime": runtime_type,
        "optional": bool(agent.get("optional", False)),
        "install_compose": str(agent.get("install_compose") or ""),
        "requires_service": requires_docker_service or aid == "general",
        "service_id": service_id if requires_docker_service else (_PERFIENT_NATIVE_RUNTIME_ID if aid == "general" else ""),
        "service_running": False,
        "service_status": "offline",
        "docker_status": "",
        "install_job": None,
        "agent_category": "available",
    }

    if has_app:
        fields["requires_service"] = False
        fields["service_id"] = ""
        fields["service_running"] = True
        fields["service_status"] = "online"
        fields["agent_category"] = "app"
        return fields

    snap_data = _resolve_docker_snapshot(snap)

    if requires_docker_service and service_id:
        spec = RUNTIME_SERVICE_SPECS[service_id]
        c_info = None
        if snap_data.get("available"):
            try:
                from routers.system import _resolve_catalog_container

                c_info = _resolve_catalog_container(snap_data, spec["container"], spec["compose_service"])
            except Exception:
                c_info = snap_data.get("by_name", {}).get(spec["container"])
        elif os.path.exists("/.dockerenv"):
            c_info = _probe_agent_http_fallback(spec)

        job = get_install_job(service_id)
        if c_info and c_info.get("status") == "running":
            c_health = (c_info.get("health") or "").lower()
            fields["service_running"] = True
            fields["service_status"] = "degraded" if c_health == "unhealthy" else ("starting" if c_health == "starting" else "online")
            fields["docker_status"] = f"running ({c_health})" if c_health else "running"
            fields["agent_category"] = "installed"
            _clear_stale_installing_flag(service_id, fields["service_status"])
        elif job and job.get("status") == "installing":
            fields["service_running"] = False
            fields["service_status"] = "installing"
            fields["docker_status"] = job.get("stage", "installing")
            fields["install_job"] = job
            fields["agent_category"] = "available"
        elif c_info:
            c_status = c_info.get("status", "stopped")
            fields["service_running"] = False
            fields["service_status"] = "offline"
            fields["docker_status"] = c_status
            fields["install_job"] = job
            fields["agent_category"] = "available"
        else:
            fields["service_running"] = False
            fields["service_status"] = "not_installed"
            fields["docker_status"] = "not installed" if snap_data.get("available") else "unavailable"
            fields["install_job"] = job
            fields["agent_category"] = "available"
        return fields

    if requires_docker_service:
        # Unknown custom docker agent without a managed compose profile
        fields["requires_service"] = True
        fields["service_running"] = agent.get("enabled", True) is not False
        fields["service_status"] = "online" if fields["service_running"] else "offline"
        fields["agent_category"] = "installed" if fields["service_running"] else "available"
        return fields

    active_rt, active_docker_agent = resolve_active_agent_runtime(snap_data)
    enabled = agent.get("enabled", True) is not False

    if aid == "general":
        # Perfient Assistant represents the native agent runtime itself (mutually exclusive with Docker runtimes).
        native_runtime_active = (not active_docker_agent) and (active_rt == "perfient")
        fields["requires_service"] = True
        fields["service_id"] = _PERFIENT_NATIVE_RUNTIME_ID
        if native_runtime_active and enabled:
            fields["service_running"] = True
            fields["service_status"] = "online"
            fields["docker_status"] = "native runtime"
            fields["agent_category"] = "installed"
        else:
            fields["service_running"] = False
            fields["service_status"] = "offline"
            fields["docker_status"] = f"inactive ({active_docker_agent} running)" if active_docker_agent else "not running"
            fields["agent_category"] = "available"
        return fields

    # User-created / profile agents (e.g. devops-assistant, research-analyst, custom YAML agents)
    # do not own a separate Docker service; they run on whichever agent runtime is currently active.
    fields["requires_service"] = False
    fields["service_id"] = ""
    if enabled:
        runtime_label = active_docker_agent or (active_rt if active_rt not in {"stopped", ""} else "perfient")
        fields["service_running"] = True
        fields["service_status"] = "online"
        fields["docker_status"] = f"runs on {runtime_label}"
        fields["agent_category"] = "installed"
    else:
        fields["service_running"] = False
        fields["service_status"] = "stopped"
        fields["docker_status"] = "disabled"
        fields["agent_category"] = "available"
    return fields


def _open_docker_client(timeout: int = 30):
    try:
        from routers.system import _get_docker_client

        client = _get_docker_client()
        if client is not None:
            return client
    except Exception:
        pass
    try:
        import docker  # type: ignore

        return docker.from_env(timeout=timeout)
    except Exception:
        return None


def _compose_help_error(spec: dict[str, Any]) -> HTTPException:
    compose_file = spec.get("compose_file") or f"docker-compose.yml"
    return HTTPException(
        status_code=503,
        detail=(
            f"Docker socket is unavailable to manage '{spec['name']}'. "
            f"Start it on the host with: docker compose -f docker-compose.yml -f {compose_file} up -d"
        ),
    )


def _find_container(client, spec: dict[str, Any], snap: dict[str, Any]):
    c_name = spec["container"]
    compose_service = spec.get("compose_service", "")
    snap_info = None
    try:
        from routers.system import _resolve_catalog_container

        snap_info = _resolve_catalog_container(snap, c_name, compose_service)
    except Exception:
        snap_info = None

    candidates = []
    if snap_info and snap_info.get("name"):
        candidates.append(snap_info["name"])
    if c_name not in candidates:
        candidates.append(c_name)

    for candidate in candidates:
        try:
            return client.containers.get(candidate)
        except Exception:
            continue

    try:
        project = snap.get("project", "")
        for container in client.containers.list(all=True):
            attrs = getattr(container, "attrs", None) or {}
            labels = (attrs.get("Config") or {}).get("Labels") or {}
            cname = (getattr(container, "name", "") or "").lstrip("/")
            if project and labels.get("com.docker.compose.project") == project and labels.get("com.docker.compose.service") == compose_service:
                return container
            if cname == c_name:
                return container
    except Exception:
        pass
    return None


def _container_status(container) -> str:
    try:
        container.reload()
    except Exception:
        pass
    attrs = getattr(container, "attrs", None) or {}
    state = attrs.get("State") or {}
    raw = getattr(container, "status", None) or state.get("Status") or ""
    return str(raw).strip().lower()


def _detect_compose_context(client, snap: dict[str, Any]) -> dict[str, Any]:
    project = (snap.get("project") or os.environ.get("COMPOSE_PROJECT_NAME", "")).strip()
    default_network = f"{project}_default" if project else ""
    storage_source = f"{project}_perfient-storage" if project else "perfient-storage"
    storage_type = "volume"

    core_container = None
    for candidate in ("core_os_backend", "perfient-core-os"):
        try:
            core_container = client.containers.get(candidate)
            break
        except Exception:
            continue

    if core_container is not None:
        attrs = getattr(core_container, "attrs", None) or {}
        labels = (attrs.get("Config") or {}).get("Labels") or {}
        if not project:
            project = (labels.get("com.docker.compose.project") or "").strip()
        networks = ((attrs.get("NetworkSettings") or {}).get("Networks") or {})
        for net_name in networks:
            if net_name in {"perfient-apps", "perfient-gaia-backend", "perfient-web-gateway-core"}:
                continue
            default_network = net_name
            break
        for mount in attrs.get("Mounts") or []:
            if mount.get("Destination") == "/data":
                if mount.get("Type") == "volume" and mount.get("Name"):
                    storage_source = mount["Name"]
                    storage_type = "volume"
                elif mount.get("Source"):
                    storage_source = mount["Source"]
                    storage_type = "bind"
                break

    existing_volumes: set[str] = set()
    try:
        existing_volumes = {getattr(v, "name", "") for v in client.volumes.list() if getattr(v, "name", "")}
    except Exception:
        existing_volumes = set()

    return {
        "project": project,
        "default_network": default_network,
        "storage_source": storage_source,
        "storage_type": storage_type,
        "existing_volumes": existing_volumes,
    }


def _ensure_network(client, network_name: str):
    if not network_name:
        return None
    try:
        return client.networks.get(network_name)
    except Exception:
        try:
            return client.networks.create(network_name, driver="bridge")
        except Exception:
            try:
                return client.networks.get(network_name)
            except Exception:
                return None


def _resolve_named_volume(vol_name: str, ctx: dict[str, Any]) -> str:
    project = ctx.get("project", "")
    existing = ctx.get("existing_volumes") or set()
    prefixed = f"{project}_{vol_name}" if project else vol_name
    if prefixed in existing:
        return prefixed
    if vol_name in existing:
        return vol_name
    return prefixed


def _resolve_active_inference_endpoint(snap: dict[str, Any]) -> tuple[str, str]:
    """Return `(engine_id, openai_v1_url)` prioritizing any currently running inference container."""
    for inf_id in INFERENCE_SERVICE_IDS:
        spec = RUNTIME_SERVICE_SPECS[inf_id]
        try:
            from routers.system import _resolve_catalog_container

            c_info = _resolve_catalog_container(snap, spec["container"], spec["compose_service"])
        except Exception:
            c_info = snap.get("by_name", {}).get(spec["container"])
        if c_info and c_info.get("status") == "running":
            return spec["engine_id"], spec["v1_url"]

    pref = (os.environ.get("INFERENCE_ENGINE", INFERENCE_ENGINE) or "llama-cpp").strip().lower()
    pref = {"llamacpp": "llama-cpp", "llama_cpp": "llama-cpp"}.get(pref, pref)
    custom_url = os.environ.get("INFERENCE_BASE_URL", INFERENCE_BASE_URL).strip().rstrip("/")
    if custom_url:
        v1_url = custom_url if custom_url.endswith("/v1") else f"{custom_url}/v1"
        return pref, v1_url

    for spec in RUNTIME_SERVICE_SPECS.values():
        if spec.get("service_kind") == "inference" and spec.get("engine_id") == pref:
            return pref, spec["v1_url"]
    return "llama-cpp", RUNTIME_SERVICE_SPECS["llama-cpp-server"]["v1_url"]


def _ensure_agent_api_key(agent_id: str) -> str:
    env_key = "GAIA_API_KEY" if agent_id == "gaia" else "HERMES_API_KEY"
    settings_key = "gaia_api_key" if agent_id == "gaia" else "hermes_api_key"
    val = (os.environ.get(env_key, "") or "").strip()
    if not val:
        settings = _load_box_settings_safe()
        val = str(settings.get(settings_key) or "").strip()
    if not val:
        val = secrets.token_hex(32)
        settings = _load_box_settings_safe()
        settings[settings_key] = val
        _save_box_settings_safe(settings)
    os.environ[env_key] = val
    try:
        import server

        setattr(server, env_key, val)
    except Exception:
        pass
    return val


def _build_service_environment(spec: dict[str, Any], snap: dict[str, Any]) -> dict[str, str]:
    rid = spec["id"]
    chat_model = os.environ.get("CHAT_MODEL_NAME", "Qwen2.5-VL-7B-Instruct-GGUF").strip() or "Qwen2.5-VL-7B-Instruct-GGUF"

    if rid == "llama-cpp-server":
        return {
            "LLAMA_ARG_HOST": "0.0.0.0",
            "LLAMA_ARG_PORT": "8080",
            "LLAMA_ARG_CTX_SIZE": os.environ.get("LLAMA_CPP_CTX_SIZE", "16384"),
            "LLAMA_ARG_N_PARALLEL": os.environ.get("LLAMA_CPP_PARALLEL", "1"),
            "LLAMA_ARG_BATCH": os.environ.get("LLAMA_CPP_BATCH_SIZE", "1024"),
            "LLAMA_ARG_UBATCH": os.environ.get("LLAMA_CPP_UBATCH_SIZE", "512"),
            "LLAMA_ARG_FLASH_ATTN": "1",
            "LLAMA_ARG_CACHE_TYPE_K": "q8_0",
            "LLAMA_ARG_CACHE_TYPE_V": "q8_0",
            "LLAMA_ARG_HF_REPO": os.environ.get("LLAMA_CPP_HF_REPO", "Qwen/Qwen2.5-Coder-7B-Instruct-GGUF:Q4_K_M"),
        }
    if rid == "lemonade-server":
        ctx_size = os.environ.get("LEMONADE_CTX_SIZE", "16384")
        batch_size = os.environ.get("LEMONADE_BATCH_SIZE", "1024")
        ubatch_size = os.environ.get("LEMONADE_UBATCH_SIZE", "512")
        env = {
            "LEMONADE_THREADS": "8",
            "LEMONADE_LLAMA_ARGS": f"--batch-size {batch_size} --ubatch-size {ubatch_size} --ctx-size {ctx_size} --flash-attn --cache-type-k q8_0 --cache-type-v q8_0",
            "LLAMA_ARG_BATCH": batch_size,
            "LLAMA_ARG_UBATCH": ubatch_size,
            "LLAMA_ARG_CTX_SIZE": ctx_size,
            "LLAMA_ARG_FLASH_ATTN": "1",
        }
        if _has_amd_gpu_devices():
            env.update({
                "AMD_VULKAN_ICD": "RADV",
                "VK_DRIVER_FILES": "/usr/share/vulkan/icd.d/radeon_icd.x86_64.json",
                "GGML_VK_VISIBLE_DEVICES": "0",
            })
        return env
    if rid == "ollama-server":
        return {
            "OLLAMA_FLASH_ATTENTION": "1",
            "OLLAMA_KV_CACHE_TYPE": "q8_0",
            "OLLAMA_KEEP_ALIVE": os.environ.get("OLLAMA_KEEP_ALIVE", "30m") or "30m",
        }
    if rid == "vllm-server":
        return {}

    engine_id, inf_v1_url = _resolve_active_inference_endpoint(snap)
    if rid == "gaia-runtime":
        gaia_key = _ensure_agent_api_key("gaia")
        lemonade_base = "http://lemonade:13305/api/v1" if engine_id == "lemonade" else inf_v1_url
        return {
            "GAIA_API_KEY": gaia_key,
            "GAIA_HOME": "/gaia-data",
            "GAIA_ALLOWED_PATHS": "/data",
            "GAIA_AUTO_APPROVE_TOOLS": "1",
            "LEMONADE_BASE_URL": lemonade_base,
            "LEMONADE_MODEL": chat_model,
        }
    if rid == "hermes-runtime":
        hermes_key = _ensure_agent_api_key("hermes")
        return {
            "API_SERVER_ENABLED": "true",
            "API_SERVER_HOST": "0.0.0.0",
            "API_SERVER_PORT": "8642",
            "API_SERVER_KEY": hermes_key,
            "OPENAI_BASE_URL": inf_v1_url,
            "OPENAI_API_KEY": os.environ.get("PERFIENT_ROUTER_VLLM_API_KEY", "").strip() or "local",
            "HERMES_INFERENCE_PROVIDER": os.environ.get("HERMES_INFERENCE_PROVIDER", "custom"),
            "HERMES_INFERENCE_MODEL": chat_model,
        }
    if rid == "openhands-runtime":
        return {
            "SANDBOX_RUNTIME_CONTAINER_IMAGE": "docker.all-hands.dev/all-hands-ai/runtime:latest",
            "LLM_BASE_URL": inf_v1_url,
            "LLM_MODEL": chat_model,
            "LLM_API_KEY": os.environ.get("PERFIENT_ROUTER_VLLM_API_KEY", "").strip() or "local",
            "WORKSPACE_BASE": "/workspace",
        }
    return {}


def _has_amd_gpu_devices() -> bool:
    for prefix in (HOST_ROOT.rstrip("/") if HOST_ROOT and HOST_ROOT != "/" else "", ""):
        kfd = Path(f"{prefix}/dev/kfd")
        dri = Path(f"{prefix}/dev/dri")
        if kfd.exists() and dri.exists():
            return True
    return False


def _amd_gpu_run_kwargs() -> dict[str, Any]:
    if not _has_amd_gpu_devices():
        return {}
    prefix = HOST_ROOT.rstrip("/") if HOST_ROOT and HOST_ROOT != "/" else ""
    group_ids: set[str] = {"44", "991", "107", "108", "109", "110", "992"}
    for dev in ("/dev/kfd", "/dev/dri"):
        dev_path = Path(f"{prefix}{dev}")
        if dev_path.exists():
            try:
                group_ids.add(str(dev_path.stat().st_gid))
            except Exception:
                pass
    return {
        "devices": ["/dev/kfd:/dev/kfd", "/dev/dri:/dev/dri"],
        "group_add": sorted(group_ids),
    }


def _agent_needs_recreate_for_inference(container, spec: dict[str, Any], snap: dict[str, Any]) -> bool:
    if spec.get("service_kind") != "agent":
        return False
    _, desired_v1 = _resolve_active_inference_endpoint(snap)
    desired_host = (urlparse(desired_v1).hostname or "").strip().lower()
    env_list = ((getattr(container, "attrs", None) or {}).get("Config") or {}).get("Env") or []
    env_map: dict[str, str] = {}
    for entry in env_list:
        if isinstance(entry, str) and "=" in entry:
            k, v = entry.split("=", 1)
            env_map[k] = v

    rid = spec["id"]
    if rid == "gaia-runtime":
        cur_url = env_map.get("LEMONADE_BASE_URL", "")
        cur_key = env_map.get("GAIA_API_KEY", "")
        expected_key = (os.environ.get("GAIA_API_KEY", "") or _load_box_settings_safe().get("gaia_api_key", "")).strip()
        if expected_key and cur_key != expected_key:
            return True
    elif rid == "hermes-runtime":
        cur_url = env_map.get("OPENAI_BASE_URL", "")
        cur_key = env_map.get("API_SERVER_KEY", "")
        expected_key = (os.environ.get("HERMES_API_KEY", "") or _load_box_settings_safe().get("hermes_api_key", "")).strip()
        if expected_key and cur_key != expected_key:
            return True
    elif rid == "openhands-runtime":
        cur_url = env_map.get("LLM_BASE_URL", "")
    else:
        return False

    cur_host = (urlparse(cur_url).hostname or "").strip().lower()
    return bool(desired_host and cur_host and cur_host != desired_host)


def _stop_peer_services(client, snap: dict[str, Any], target_runtime_id: str, service_kind: str) -> list[str]:
    stopped: list[str] = []
    peer_ids = AGENT_SERVICE_IDS if service_kind == "agent" else INFERENCE_SERVICE_IDS
    for peer_id in peer_ids:
        if peer_id == target_runtime_id:
            continue
        peer_spec = RUNTIME_SERVICE_SPECS[peer_id]
        container = _find_container(client, peer_spec, snap)
        if container is None:
            continue
        if _container_status(container) == "running":
            logger.info("Stopping peer %s runtime '%s' (%s) before starting '%s'", service_kind, peer_id, peer_spec["container"], target_runtime_id)
            container.stop(timeout=15)
            stopped.append(peer_id)
    return stopped


def _image_exists_locally(client, image_name: str) -> bool:
    if not image_name:
        return False
    try:
        client.images.get(image_name)
        return True
    except Exception:
        return False


def _image_id_for_tag(client, image_name: str) -> str:
    try:
        img = client.images.get(image_name)
        img_id = getattr(img, "id", "")
        return img_id.strip() if isinstance(img_id, str) else ""
    except Exception:
        return ""


def _ensure_image_ready(client, spec: dict[str, Any], *, on_stage=None, pull_latest: bool = False) -> str:
    build_subdir = spec.get("build_subdir")
    target_image = spec["image"]
    if build_subdir:
        if _image_exists_locally(client, target_image):
            return target_image
        build_path = Path(AGENTS_DIR) / build_subdir
        if not build_path.is_dir():
            raise HTTPException(status_code=500, detail=f"Agent build context not found at '{build_path}'.")
        if on_stage:
            on_stage(f"Building Docker image for {spec['name']}...")
        result = client.images.build(path=str(build_path), tag=target_image, rm=True)
        # Support both `(Image, log_iter)` (real docker-py) and simple mocked returns
        if isinstance(result, tuple) and len(result) == 2:
            for _chunk in result[1]:
                pass
        return target_image

    has_local = _image_exists_locally(client, target_image)
    if pull_latest and target_image.endswith(":latest"):
        if on_stage:
            on_stage(f"Checking for latest Docker image '{target_image}'...")
        try:
            client.images.pull(target_image)
            return target_image
        except Exception as exc:
            if has_local:
                logger.warning(
                    "Could not pull latest image '%s' (%s); using cached local image.",
                    target_image,
                    exc,
                )
                return target_image
            raise

    if has_local:
        return target_image
    if on_stage:
        on_stage(f"Pulling Docker image '{target_image}'...")
    client.images.pull(target_image)
    return target_image


def _create_and_start_container(client, spec: dict[str, Any], snap: dict[str, Any], image_name: str):
    ctx = _detect_compose_context(client, snap)
    env_vars = _build_service_environment(spec, snap)
    volumes: dict[str, dict[str, str]] = {}
    for vol in spec.get("volumes", []):
        if vol.get("storage"):
            vol_src = ctx["storage_source"]
        else:
            vol_src = _resolve_named_volume(vol["name"], ctx)
        volumes[vol_src] = {"bind": vol["bind"], "mode": vol.get("mode", "rw")}

    labels = {
        "com.perfient.managed": "true",
        "com.perfient.service-kind": spec["service_kind"],
        "com.docker.compose.service": spec["compose_service"],
    }
    if ctx["project"]:
        labels["com.docker.compose.project"] = ctx["project"]

    ports = None
    if spec.get("internal_port") and spec.get("default_host_port"):
        host_port = int(os.environ.get(spec["host_port_env"], str(spec["default_host_port"])) or spec["default_host_port"])
        ports = {f"{spec['internal_port']}/tcp": ("127.0.0.1", host_port)}

    command = spec.get("command")
    if spec["id"] == "vllm-server":
        command = [
            "--model",
            os.environ.get("VLLM_MODEL", "Qwen/Qwen2.5-7B-Instruct").strip() or "Qwen/Qwen2.5-7B-Instruct",
            "--host",
            "0.0.0.0",
            "--port",
            "8000",
            "--enable-prefix-caching",
            "--max-model-len",
            os.environ.get("VLLM_MAX_MODEL_LEN", "16384").strip() or "16384",
        ]

    default_net_name = ctx["default_network"]
    backend_net_name = "perfient-gaia-backend"
    _ensure_network(client, default_net_name)
    _ensure_network(client, backend_net_name)

    network_order = (
        [backend_net_name, default_net_name]
        if spec["id"] == "gaia-runtime"
        else [default_net_name, backend_net_name]
    )
    ordered_networks = [n for idx, n in enumerate(network_order) if n and n not in network_order[:idx]]
    primary_net = ordered_networks[0] if ordered_networks else backend_net_name

    create_kwargs: dict[str, Any] = {
        "name": spec["container"],
        "detach": True,
        "environment": env_vars,
        "volumes": volumes,
        "labels": labels,
        "network": primary_net,
        "restart_policy": {"Name": "unless-stopped"},
    }
    if ports:
        create_kwargs["ports"] = ports
    if command is not None:
        create_kwargs["command"] = command

    if spec["id"] == "lemonade-server":
        create_kwargs.update(_amd_gpu_run_kwargs())

    alias = spec["compose_service"]
    try:
        import docker  # type: ignore

        if hasattr(client, "api") and hasattr(docker, "types") and hasattr(docker.types, "NetworkingConfig"):
            endpoint_cfg = client.api.create_endpoint_config(aliases=[alias])
            create_kwargs["networking_config"] = docker.types.NetworkingConfig({primary_net: endpoint_cfg})
    except Exception:
        pass

    container = client.containers.create(image_name, **create_kwargs)

    for net_name in ordered_networks[1:]:
        net = _ensure_network(client, net_name)
        if net is not None:
            try:
                net.connect(container, aliases=[alias])
            except TypeError:
                net.connect(container)
            except Exception as exc:
                logger.warning("Could not attach container '%s' to network '%s': %s", spec["container"], net_name, exc)

    container.start()
    container.reload()
    return container


def _schedule_inference_warmup(spec: dict[str, Any]) -> None:
    """Warm up the primary chat model in the background so the first user turn avoids cold-load lag."""
    if not os.path.exists("/.dockerenv"):
        return
    health_url = str(spec.get("health_url") or "").strip()
    api_url = str(spec.get("api_url") or "").strip()
    chat_model = (os.environ.get("CHAT_MODEL_NAME", "Qwen2.5-VL-7B-Instruct-GGUF") or "").strip()
    if not health_url or not api_url or not chat_model:
        return

    def _warm():
        try:
            import requests

            deadline = time.time() + 45.0
            while time.time() < deadline:
                try:
                    hr = requests.get(health_url, timeout=2.0)
                    if hr.status_code < 400:
                        break
                except Exception:
                    pass
                time.sleep(1.5)
            else:
                return

            resp = requests.post(
                f"{api_url.rstrip('/')}/chat/completions",
                json={
                    "model": chat_model,
                    "messages": [{"role": "user", "content": "ok"}],
                    "max_tokens": 1,
                    "stream": False,
                },
                timeout=120,
            )
            if resp.ok:
                try:
                    import server as _srv

                    if hasattr(_srv, "mark_local_inference_active"):
                        _srv.mark_local_inference_active()
                except Exception:
                    pass
        except Exception as exc:
            logger.debug("Inference warmup skipped for %s: %s", spec.get("id"), exc)

    threading.Thread(target=_warm, daemon=True).start()


def _apply_active_runtime_state(spec: dict[str, Any]) -> None:
    settings = _load_box_settings_safe()
    if spec["service_kind"] == "inference":
        engine_id = spec["engine_id"]
        os.environ["INFERENCE_ENGINE"] = engine_id
        # Clear any custom INFERENCE_BASE_URL pointing at a previous internal engine host
        custom_url = os.environ.get("INFERENCE_BASE_URL", "").strip()
        if custom_url:
            host = (urlparse(custom_url).hostname or "").strip().lower()
            if host in {"llama-cpp", "lemonade", "ollama", "vllm"} and host != spec["compose_service"]:
                os.environ["INFERENCE_BASE_URL"] = ""
        settings["active_inference_engine"] = engine_id
        _save_box_settings_safe(settings)
        try:
            import server

            server.INFERENCE_ENGINE = engine_id
        except Exception:
            pass
        _schedule_inference_warmup(spec)
    elif spec["service_kind"] == "agent":
        agent_id = spec["agent_id"]
        os.environ["AGENT_RUNTIME"] = agent_id
        settings["active_agent_runtime"] = agent_id
        agent_states = dict(settings.get("agent_states") or {})
        agent_states[agent_id] = True
        settings["agent_states"] = agent_states
        _save_box_settings_safe(settings)
        try:
            import server

            server.AGENT_RUNTIME = agent_id
            server.AGENTS = server.load_agents()
        except Exception:
            pass


def _execute_install_locked(client, spec: dict[str, Any], *, on_stage=None) -> dict[str, Any]:
    snap = _resolve_docker_snapshot()
    stopped_services = _stop_peer_services(client, snap, spec["id"], spec["service_kind"])

    # Refresh snapshot after stopping peers so inference endpoint reflects actual state
    snap = _resolve_docker_snapshot()
    existing = _find_container(client, spec, snap)
    needs_recreate = existing is not None and _agent_needs_recreate_for_inference(existing, spec, snap)
    already_pulled_latest = False

    if (
        existing is not None
        and not needs_recreate
        and not spec.get("build_subdir")
        and spec["image"].endswith(":latest")
        and _container_status(existing) != "running"
    ):
        _ensure_image_ready(client, spec, on_stage=on_stage, pull_latest=True)
        already_pulled_latest = True
        latest_img_id = _image_id_for_tag(client, spec["image"])
        existing_img_id = str((getattr(existing, "attrs", None) or {}).get("Image") or "").strip()
        if latest_img_id and existing_img_id and latest_img_id != existing_img_id:
            needs_recreate = True

    if existing is not None and not needs_recreate:
        status = _container_status(existing)
        if status != "running":
            if on_stage:
                on_stage(f"Starting container '{spec['container']}'...")
            existing.start()
            existing.reload()
        container = existing
    else:
        if existing is not None and needs_recreate:
            if _container_status(existing) == "running":
                existing.stop(timeout=15)
            existing.remove()
        image_name = (
            spec["image"]
            if already_pulled_latest
            else _ensure_image_ready(client, spec, on_stage=on_stage, pull_latest=True)
        )
        if on_stage:
            on_stage(f"Creating & starting '{spec['container']}'...")
        container = _create_and_start_container(client, spec, snap, image_name)

    _apply_active_runtime_state(spec)
    attrs = getattr(container, "attrs", None) or {}
    c_health = ((attrs.get("State") or {}).get("Health") or {}).get("Status", "")
    final_status = "starting" if c_health == "starting" else "online"
    docker_status = f"running ({c_health})" if c_health else "running"

    return {
        "ok": True,
        "id": spec["id"],
        "service_kind": spec["service_kind"],
        "in_progress": False,
        "status": final_status,
        "docker_status": docker_status,
        "stopped_services": stopped_services,
        "message": f"{spec['name']} started.",
    }


def _run_background_install(spec: dict[str, Any]) -> None:
    rid = spec["id"]
    client = _open_docker_client(timeout=1800)
    if client is None:
        _set_install_job(rid, status="error", stage="Docker unavailable", error="Docker socket is unavailable.")
        return

    def _on_stage(msg: str) -> None:
        _set_install_job(rid, status="installing", stage=msg)

    try:
        with _RUNTIME_SWITCH_LOCK:
            result = _execute_install_locked(client, spec, on_stage=_on_stage)
        _set_install_job(
            rid,
            status="online",
            stage="Service running",
            error="",
            stopped_services=result.get("stopped_services", []),
        )
    except Exception as exc:
        logger.exception("Background install failed for runtime '%s'", rid)
        _set_install_job(rid, status="error", stage="Install failed", error=str(exc))
    finally:
        try:
            client.close()
        except Exception:
            pass


def install_runtime_service(runtime_id: str, *, sync: bool = False) -> dict[str, Any]:
    """Install/start an optional agent or inference service, enforcing single-active per kind."""
    spec = get_service_spec(runtime_id)
    if not spec:
        raise HTTPException(status_code=404, detail=f"Runtime service '{runtime_id}' is not managed or not found.")

    rid = spec["id"]
    service_kind = spec["service_kind"]

    if rid == _PERFIENT_NATIVE_RUNTIME_ID:
        stopped_services: list[str] = []
        with _RUNTIME_SWITCH_LOCK:
            client = _open_docker_client(timeout=30)
            if client is not None:
                try:
                    snap = _resolve_docker_snapshot()
                    stopped_services = _stop_peer_services(client, snap, rid, "agent")
                finally:
                    try:
                        client.close()
                    except Exception:
                        pass
            _apply_active_runtime_state(spec)
        return {
            "ok": True,
            "id": rid,
            "service_kind": "agent",
            "in_progress": False,
            "status": "online",
            "docker_status": "native runtime",
            "stopped_services": stopped_services,
            "message": f"{spec['name']} activated.",
        }

    with _INSTALL_JOBS_LOCK:
        for job_id, job in _RUNTIME_INSTALL_JOBS.items():
            if job.get("status") == "installing":
                peer_spec = RUNTIME_SERVICE_SPECS.get(job_id)
                if job_id == rid:
                    return {
                        "ok": True,
                        "id": rid,
                        "service_kind": service_kind,
                        "in_progress": True,
                        "status": "installing",
                        "stage": job.get("stage", "Installing..."),
                        "install_job": dict(job),
                    }
                if peer_spec and peer_spec.get("service_kind") == service_kind:
                    raise HTTPException(
                        status_code=409,
                        detail=f"Another {service_kind} service ('{peer_spec['name']}') is currently installing.",
                    )

    client = _open_docker_client(timeout=1800 if sync else 30)
    if client is None:
        raise _compose_help_error(spec)

    if sync:
        try:
            with _RUNTIME_SWITCH_LOCK:
                result = _execute_install_locked(client, spec)
            _set_install_job(
                rid,
                status="online",
                stage="Service running",
                error="",
                stopped_services=result.get("stopped_services", []),
            )
            return result
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Could not start '{spec['name']}': {exc}") from exc
        finally:
            try:
                client.close()
            except Exception:
                pass

    # Decide fast-path vs background pull/build while holding lock briefly
    try:
        snap = _resolve_docker_snapshot()
        existing = _find_container(client, spec, snap)
        needs_recreate = existing is not None and _agent_needs_recreate_for_inference(existing, spec, snap)
        needs_image_fetch = (existing is None or needs_recreate) and not _image_exists_locally(client, spec["image"])
    finally:
        try:
            client.close()
        except Exception:
            pass

    if not needs_image_fetch:
        fast_client = _open_docker_client(timeout=60)
        if fast_client is None:
            raise _compose_help_error(spec)
        try:
            with _RUNTIME_SWITCH_LOCK:
                result = _execute_install_locked(fast_client, spec)
            _set_install_job(
                rid,
                status="online",
                stage="Service running",
                error="",
                stopped_services=result.get("stopped_services", []),
            )
            return result
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Could not start '{spec['name']}': {exc}") from exc
        finally:
            try:
                fast_client.close()
            except Exception:
                pass

    initial_stage = f"Building Docker image for {spec['name']}..." if spec.get("build_subdir") else f"Pulling Docker image '{spec['image']}'..."
    job = _set_install_job(rid, status="installing", stage=initial_stage, error="", stopped_services=[])
    threading.Thread(target=_run_background_install, args=(spec,), name=f"install-{rid}", daemon=True).start()
    return {
        "ok": True,
        "id": rid,
        "service_kind": service_kind,
        "in_progress": True,
        "status": "installing",
        "stage": initial_stage,
        "install_job": job,
        "message": f"Started background installation of {spec['name']}.",
    }


def stop_runtime_service(runtime_id: str) -> dict[str, Any]:
    """Stop a running optional agent or inference Docker container."""
    spec = get_service_spec(runtime_id)
    if not spec:
        raise HTTPException(status_code=404, detail=f"Runtime service '{runtime_id}' is not managed or not found.")

    rid = spec["id"]
    if rid == _PERFIENT_NATIVE_RUNTIME_ID:
        with _RUNTIME_SWITCH_LOCK:
            settings = _load_box_settings_safe()
            raw_rt = str(settings.get("active_agent_runtime") or os.environ.get("AGENT_RUNTIME", "perfient")).strip().lower()
            was_running = raw_rt in {"perfient", "native", ""}
            settings["active_agent_runtime"] = "stopped"
            os.environ["AGENT_RUNTIME"] = "stopped"
            _save_box_settings_safe(settings)
            try:
                import server

                server.AGENT_RUNTIME = "stopped"
            except Exception:
                pass
        return {
            "ok": True,
            "id": rid,
            "service_kind": "agent",
            "status": "offline",
            "was_running": was_running,
            "message": f"{spec['name']} stopped.",
        }

    client = _open_docker_client(timeout=30)
    if client is None:
        raise _compose_help_error(spec)

    try:
        with _RUNTIME_SWITCH_LOCK:
            snap = _resolve_docker_snapshot()
            container = _find_container(client, spec, snap)
            was_running = container is not None and _container_status(container) == "running"
            if was_running:
                container.stop(timeout=15)
                container.reload()
            if spec["service_kind"] == "agent":
                settings = _load_box_settings_safe()
                agent_states = dict(settings.get("agent_states") or {})
                agent_states[spec["agent_id"]] = False
                settings["agent_states"] = agent_states
                settings["active_agent_runtime"] = "stopped"
                os.environ["AGENT_RUNTIME"] = "stopped"
                _save_box_settings_safe(settings)
                try:
                    import server

                    server.AGENT_RUNTIME = "stopped"
                except Exception:
                    pass
            elif spec["service_kind"] == "inference":
                settings = _load_box_settings_safe()
                if settings.get("active_inference_engine") == spec["engine_id"]:
                    settings["active_inference_engine"] = ""
                    _save_box_settings_safe(settings)
        _set_install_job(rid, status="offline", stage="Stopped", error="")
        return {
            "ok": True,
            "id": rid,
            "service_kind": spec["service_kind"],
            "status": "offline",
            "was_running": was_running,
            "message": f"{spec['name']} stopped." if was_running else f"{spec['name']} is not running.",
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Could not stop '{spec['name']}': {exc}") from exc
    finally:
        try:
            client.close()
        except Exception:
            pass
