"""
Platform and box settings configuration schemas.
"""
from __future__ import annotations
from typing import Any
from pydantic import BaseModel, Field


class BoxSettingsUpdate(BaseModel):
    device_access: bool | None = None
    ai_write_access: bool | None = None
    internet_access: bool | None = None
    relaxed_web_query: bool | None = None
    internet_access_agents: list[str] | None = None
    internet_access_plugins: list[str] | None = None
    internet_access_apps: list[str] | None = None
    openrouter_api_key: str | None = None
    openrouter_model: str | None = None
    terminal_access_level: str | None = None
    terminal_auto_run: bool | None = None
    terminal_custom_allowed_commands: list[str] | None = None
    terminal_allow_chaining: bool | None = None
    app_states: dict[str, bool] | None = None


class SystemSettingsUpdate(BaseModel):
    settings: dict[str, Any] = Field(default_factory=dict)
