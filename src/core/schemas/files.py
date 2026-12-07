"""
File system, storage directory, and transfer schemas.
"""
from __future__ import annotations
from pydantic import BaseModel, Field


class FolderRequest(BaseModel):
    path: str = "."
    name: str = Field(min_length=1, max_length=255)


class FilePathRequest(BaseModel):
    path: str = Field(min_length=1)


class RenameRequest(BaseModel):
    path: str = Field(min_length=1)
    name: str = Field(min_length=1, max_length=255)


class BatchPathsRequest(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=1000)


class BatchTransferRequest(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=1000)
    destination: str = "."
