"""
Platform settings management for PerfientOS.
"""
from __future__ import annotations
import json
import threading
from pathlib import Path
from typing import Any

from core.config import (
    DEFAULT_BOX_SETTINGS,
    PERFIENT_ROUTER_DEFAULT_MODEL,
    SETTINGS_PATH,
)

SETTINGS_LOCK = threading.Lock()


def load_settings() -> dict[str, Any]:
    """Load persisted platform settings with defaults applied."""
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as handle:
            stored = json.load(handle)
    except (OSError, ValueError):
        stored = {}

    settings = dict(DEFAULT_BOX_SETTINGS)
    if isinstance(stored, dict):
        settings["device_access"] = stored.get("device_access", True) is not False
        settings["ai_write_access"] = stored.get("ai_write_access") is True
        settings["internet_access"] = stored.get("internet_access") is True
        settings["relaxed_web_query"] = stored.get("relaxed_web_query") is True
        settings["internet_access_agents"] = list(
            stored.get("internet_access_agents", ["general"])
            if isinstance(stored.get("internet_access_agents"), list)
            else ["general"]
        )
        settings["internet_access_plugins"] = list(
            stored.get("internet_access_plugins", [])
            if isinstance(stored.get("internet_access_plugins"), list)
            else []
        )
        settings["internet_access_apps"] = list(
            stored.get("internet_access_apps", [])
            if isinstance(stored.get("internet_access_apps"), list)
            else []
        )
        settings["perfient_router_model"] = str(
            stored.get("perfient_router_model") or PERFIENT_ROUTER_DEFAULT_MODEL
        ).strip()

        app_states = dict(DEFAULT_BOX_SETTINGS.get("app_states", {}))
        if isinstance(stored.get("app_states"), dict):
            for k, v in stored["app_states"].items():
                app_states[k] = bool(v)
        settings["app_states"] = app_states

        settings["user_code_projects"] = list(stored.get("user_code_projects") or [])
        if "terminal_access_level" in stored:
            settings["terminal_access_level"] = str(stored["terminal_access_level"]).strip()
        if "terminal_auto_run" in stored:
            settings["terminal_auto_run"] = bool(stored["terminal_auto_run"])
        if "terminal_custom_allowed_commands" in stored and isinstance(stored["terminal_custom_allowed_commands"], list):
            settings["terminal_custom_allowed_commands"] = list(stored["terminal_custom_allowed_commands"])
        if "terminal_allow_chaining" in stored:
            settings["terminal_allow_chaining"] = bool(stored["terminal_allow_chaining"])

    return settings


def save_settings(settings: dict[str, Any]) -> None:
    """Save platform settings atomically to disk (never persist server-only API secrets)."""
    cleaned = dict(settings)
    cleaned.pop("openrouter_api_key", None)
    cleaned.pop("openrouter_model", None)
    with SETTINGS_LOCK:
        target = Path(SETTINGS_PATH)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(cleaned, handle, indent=2)
        tmp.replace(target)
