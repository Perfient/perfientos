"""
Perfient OS SDK: Settings & Configuration Access for Apps.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict

from ai.model_registry import model_registry
from core.config import DEFAULT_BOX_SETTINGS, PERFIENT_ROUTER_DEFAULT_MODEL, SETTINGS_PATH

logger = logging.getLogger("perfient.sdk.settings")


class SettingsService:
    def __init__(self, app_id: str):
        self.app_id = app_id

    def get_all(self) -> Dict[str, Any]:
        try:
            if os.path.exists(SETTINGS_PATH):
                with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                    stored = json.load(f)
                    settings = dict(DEFAULT_BOX_SETTINGS)
                    settings.update(stored)
                    settings.pop("openrouter_api_key", None)
                    settings.pop("openrouter_model", None)
                    return settings
        except Exception as exc:
            logger.warning(f"[{self.app_id}] Failed to load settings: {exc}")
        return dict(DEFAULT_BOX_SETTINGS)

    def get(self, key: str, default: Any = None) -> Any:
        return self.get_all().get(key, default)

    def get_perfient_router_model(self) -> str:
        model = (
            self.get("perfient_router_model")
            or os.environ.get("PERFIENT_ROUTER_DEFAULT_MODEL")
            or PERFIENT_ROUTER_DEFAULT_MODEL
        )
        return str(model).strip()

    def is_perfient_router_configured(self) -> bool:
        return model_registry.has_any_configured_provider()
