"""
Code development, workspace file operations, and execution schemas.
"""
from __future__ import annotations
from pydantic import BaseModel, Field


class CodeFileChange(BaseModel):
    path: str = Field(min_length=1, max_length=2048)
    content: str = Field(max_length=2_000_000)


class CodeApplyRequest(BaseModel):
    project_path: str = Field(min_length=1, max_length=2048)
    files: list[CodeFileChange] = Field(min_length=1, max_length=50)
    user_approved: bool = False


class CodeExecuteRequest(BaseModel):
    project_path: str = Field(min_length=1, max_length=2048)
    command: str = Field(min_length=1, max_length=2000)
    user_approved: bool = False


class AllowCommandRequest(BaseModel):
    command: str
