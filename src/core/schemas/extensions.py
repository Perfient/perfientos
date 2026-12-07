"""
App Hub, plugin, and extension management schemas.
"""
from __future__ import annotations
from typing import Any
from pydantic import BaseModel, Field


class ExtensionCreateRequest(BaseModel):
    kind: str = Field(min_length=1, max_length=20)
    values: dict[str, Any]


class ExtensionActionRequest(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
