"""
Box configuration, environment, internet access, and connection parameters router for Perfient Core.
"""
import logging
import os
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

import server
from ai.model_registry import SUPPORTED_ROUTER_PROVIDERS, model_registry
from core.config import BUILTIN_CORE_APPS, PERFIENT_ROUTER_DEFAULT_MODEL

router = APIRouter(prefix="/api/settings", tags=["settings"])

_NEVER_REVEAL_ENV_PREFIXES = (
    "POLAR_",
    "MISTRAL_EU_API_KEY",
    "SCALEWAY_EU_API_KEY",
    "AZURE_OPENAI_EU_API_KEY",
    "VERTEX_EU_API_KEY",
    "PERFIENT_ROUTER_VLLM_API_KEY",
    "PERFIENT_BYOK_ENCRYPTION_KEY",
    "PERFIENT_CLOUD_ROUTER_API_KEY",
)


class BoxSettingsUpdate(BaseModel):
    device_access: bool | None = None
    ai_write_access: bool | None = None
    internet_access: bool | None = None
    relaxed_web_query: bool | None = None
    internet_access_agents: list[str] | None = None
    internet_access_plugins: list[str] | None = None
    internet_access_apps: list[str] | None = None
    perfient_router_model: str | None = None
    app_states: dict[str, bool] | None = None
    terminal_access_level: str | None = None
    terminal_auto_run: bool | None = None
    terminal_custom_allowed_commands: list[str] | None = None
    terminal_allow_chaining: bool | None = None


def _attach_router_status(settings: dict) -> dict:
    settings.pop("openrouter_api_key", None)
    settings.pop("openrouter_model", None)
    settings["perfient_router_model"] = str(
        settings.get("perfient_router_model") or PERFIENT_ROUTER_DEFAULT_MODEL
    ).strip()
    settings["perfient_router_configured"] = model_registry.has_any_configured_provider()
    settings["perfient_router_providers"] = {
        p: model_registry.is_provider_configured(p)
        for p in sorted(SUPPORTED_ROUTER_PROVIDERS)
    }
    return settings


@router.get('')
@router.get('/')
def get_box_settings():
    settings = server._load_box_settings()
    settings["searxng_url"] = server.SEARXNG_URL
    _attach_router_status(settings)
    app_states = settings.get("app_states") or {}
    for app_id in BUILTIN_CORE_APPS:
        if app_id not in app_states:
            app_states[app_id] = True
    settings["app_states"] = app_states
    settings["device_access"] = settings.get("device_access", True) is not False
    tunnel_status = server._get_device_access_tunnel_status()
    settings["device_access_tunnel_active"] = tunnel_status.get("tunnel_active", False)
    settings["terminal_access_level"] = settings.get("terminal_access_level", "extended")
    settings["terminal_auto_run"] = bool(settings.get("terminal_auto_run", False))
    settings["terminal_custom_allowed_commands"] = settings.get("terminal_custom_allowed_commands", ["mkdir", "touch", "ls", "rm", "cp", "mv", "cat"])
    settings["terminal_allow_chaining"] = bool(settings.get("terminal_allow_chaining", False))
    return settings


@router.get('/internet')
def get_internet_settings(request: Request, response: Response):
    """Return internet access settings, available agents and apps, and SearXNG instance URL."""
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    settings = server._load_box_settings()
    manifests = server._internet_app_manifests()
    plugin_manifests = server._internet_plugin_manifests()
    agents_list = [
        {"id": a["id"], "name": a["name"], "description": a.get("description", ""), "icon": a.get("icon", "💬")}
        for a in server.AGENTS.values()
    ]
    plugins_list = [
        {
            "id": m["id"],
            "name": m.get("name", m["id"]),
            "description": m.get("description", ""),
            "connected": bool(m.get("connected", False)),
        }
        for m in plugin_manifests
    ]
    apps_list = [
        {"id": m["id"], "name": m.get("name", m["id"]), "description": m.get("description", "")}
        for m in manifests
    ]
    device_access = settings.get("device_access", True) is not False
    tunnel_info = server._get_device_access_tunnel_status()
    return {
        "searxng_url": server.SEARXNG_URL,
        "searxng_search_url": f"{server.SEARXNG_URL.rstrip('/')}/search",
        "device_access": device_access,
        "device_access_tunnel_active": tunnel_info.get("tunnel_active", False),
        "device_access_status": tunnel_info.get("status", "stopped"),
        "internet_access": settings.get("internet_access", False),
        "relaxed_web_query": settings.get("relaxed_web_query", False),
        "internet_access_agents": settings.get("internet_access_agents", []),
        "internet_access_plugins": settings.get("internet_access_plugins", []),
        "internet_access_apps": settings.get("internet_access_apps", []),
        "available_agents": agents_list,
        "available_plugins": plugins_list,
        "available_apps": apps_list,
    }


@router.get('/environment')
def get_environment_settings(request: Request, response: Response, reveal: bool = False):
    """Show appliance .env values in authenticated Settings; mask server secrets strictly."""
    server._require_app_hub_session(request)
    response.headers["Cache-Control"] = "no-store"
    env_path = Path(os.environ.get("PERFIENT_ENV_FILE", "/app-config/.env"))
    if not env_path.is_file():
        raise HTTPException(status_code=404, detail="The appliance environment file is unavailable.")
    items = []
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, value = line.split("=", 1)
            name, value = name.strip(), value.strip()
            if name.startswith("export "):
                name = name[7:].strip()
            upper_name = name.upper()
            server_only_secret = upper_name.startswith(_NEVER_REVEAL_ENV_PREFIXES)
            sensitive = server_only_secret or any(
                part in upper_name for part in ("SECRET", "PASSWORD", "TOKEN", "API_KEY", "ENCRYPTION_KEY", "CREDENTIAL")
            )
            allow_reveal = reveal and not server_only_secret
            items.append({
                "name": name,
                "value": value if (allow_reveal or not sensitive) else ("••••••••" if value else "Not set"),
                "sensitive": sensitive,
                "configured": bool(value),
            })
    except OSError as exc:
        logging.getLogger(__name__).exception("Could not read appliance environment settings")
        raise HTTPException(status_code=500, detail="Could not read the appliance environment file.") from exc
    return {"items": items, "secrets_revealed": reveal}


@router.get('/connection')
def get_connection_settings(request: Request, response: Response, reveal: bool = False):
    """Return the authenticated box's OpenAI-compatible GAIA connection details."""
    server._require_app_hub_session(request)
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    return {
        "name": "Perfient Box",
        "model": server.GAIA_AGENT_MODEL,
        "api_key_configured": bool(server.GAIA_API_KEY),
        "api_key": server.GAIA_API_KEY if reveal else "",
        "api_key_revealed": reveal,
        "api_key_header": "Authorization",
        "authorization_scheme": "Bearer",
        "api_style": "Chat Completions",
        "docker_base_url": "http://gaia:8080/v1",
        "docker_network": "perfient-gaia-backend",
    }


@router.put('')
@router.put('/')
def update_box_settings(update: BoxSettingsUpdate):
    settings = server._load_box_settings()
    if update.device_access is not None:
        settings["device_access"] = bool(update.device_access)
        server._apply_device_access_tunnel(bool(update.device_access))
    if update.ai_write_access is not None:
        settings["ai_write_access"] = bool(update.ai_write_access)
    if update.relaxed_web_query is not None:
        settings["relaxed_web_query"] = bool(update.relaxed_web_query)
    if update.internet_access_agents is not None:
        settings["internet_access_agents"] = [str(a).strip() for a in update.internet_access_agents if str(a).strip()]
    if update.internet_access_plugins is not None:
        settings["internet_access_plugins"] = [str(a).strip() for a in update.internet_access_plugins if str(a).strip()]
    if update.internet_access_apps is not None:
        settings["internet_access_apps"] = [str(a).strip() for a in update.internet_access_apps if str(a).strip()]
    if update.internet_access is not None:
        settings["internet_access"] = bool(update.internet_access)
    elif update.internet_access_agents is not None or update.internet_access_apps is not None or update.internet_access_plugins is not None:
        settings["internet_access"] = bool(settings.get("internet_access_agents") or settings.get("internet_access_apps") or settings.get("internet_access_plugins"))
    if update.perfient_router_model is not None:
        chosen = update.perfient_router_model.strip() or PERFIENT_ROUTER_DEFAULT_MODEL
        if model_registry.get_model(chosen) is None:
            raise HTTPException(status_code=400, detail=f"Unknown Perfient Router model: {chosen}")
        settings["perfient_router_model"] = chosen
    if update.app_states is not None:
        current_app_states = settings.get("app_states") or {}
        for app_id, state in update.app_states.items():
            current_app_states[str(app_id)] = bool(state)
        settings["app_states"] = current_app_states
    if update.terminal_access_level is not None:
        settings["terminal_access_level"] = str(update.terminal_access_level).strip().lower()
    if update.terminal_auto_run is not None:
        settings["terminal_auto_run"] = bool(update.terminal_auto_run)
    if update.terminal_custom_allowed_commands is not None:
        settings["terminal_custom_allowed_commands"] = [
            str(c).strip().lower() for c in update.terminal_custom_allowed_commands if str(c).strip()
        ]
    if update.terminal_allow_chaining is not None:
        settings["terminal_allow_chaining"] = bool(update.terminal_allow_chaining)

    try:
        server._apply_internet_access(settings)
    except Exception as exc:
        logging.getLogger(__name__).exception("Could not update internet access")
        raise HTTPException(status_code=503, detail=f"Could not update internet access: {exc}") from exc
    server._save_box_settings(settings)
    settings["searxng_url"] = server.SEARXNG_URL
    return _attach_router_status(settings)
