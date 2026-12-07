"""
Perfient OS SDK: Settings & Configuration Access for Apps.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict

from core.config import DEFAULT_BOX_SETTINGS, SETTINGS_PATH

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
                    return settings
        except Exception as exc:
            logger.warning(f"[{self.app_id}] Failed to load settings: {exc}")
        return dict(DEFAULT_BOX_SETTINGS)

    def get(self, key: str, default: Any = None) -> Any:
        return self.get_all().get(key, default)

    def get_openrouter_api_key(self) -> str:
        key = self.get("openrouter_api_key") or os.environ.get("OPENROUTER_API_KEY") or ""
        return str(key).strip()

    def get_openrouter_model(self) -> str:
        model = self.get("openrouter_model") or os.environ.get("OPENROUTER_DEFAULT_MODEL") or "anthropic/claude-3.5-sonnet"
        return str(model).strip()
