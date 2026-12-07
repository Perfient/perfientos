"""
Chat, messaging, and frontier model routing schemas.
"""
from __future__ import annotations
from typing import Any
from pydantic import BaseModel, Field


class ChatAttachment(BaseModel):
    name: str = Field(max_length=255)
    kind: str
    mime_type: str
    content: str = Field(default="", max_length=15_000_000)
    path: str | None = Field(default=None, max_length=2048)


class ChatRequest(BaseModel):
    prompt: str | None = None
    query: str | None = None
    model: str | None = None
    chat_id: str | None = None
    agent: str | None = None
    history: list[dict[str, Any]] = Field(default_factory=list, max_length=500)
    mode: str = "chat"
    project_path: str | None = Field(default=None, max_length=2048)
    project_context: str | None = Field(default=None, max_length=5_000_000)
    code_allow_write: bool = False
    code_allow_execute: bool = False
    temperature: float = 0.2
    max_tokens: int = 2048
    image_prompt: str | None = None
    frontier_model: str | None = None
    attachments: list[ChatAttachment] = Field(default_factory=list)
    target_folder: str | None = Field(default=None, max_length=2048)
    target_skill: str | None = Field(default=None, max_length=128)
    target_agent: str | None = Field(default=None, max_length=128)
    target_plugin: str | None = Field(default=None, max_length=128)


class FrontierStreamRequest(BaseModel):
    prompt: str = ""
    model_target: str = "anthropic/claude-3.5-sonnet"
    conversation_history: list[dict[str, Any]] = Field(default_factory=list)
    system_prompt: str | None = None
    temperature: float = 0.3
    max_tokens: int = 4096


class ChatRecord(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    messages: list[dict[str, Any]] = Field(max_length=500)
    project: str | None = None
