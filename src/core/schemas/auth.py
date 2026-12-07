"""
Authentication, session, and user management schemas.
"""
from __future__ import annotations
from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1)


class SetupRequest(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=8)


class UserCreateRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1)
    role: str = "Standard"


class UserDeleteRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)


class UserPasswordUpdateRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    new_password: str = Field(min_length=1)


class UserUsernameUpdateRequest(BaseModel):
    old_username: str = Field(min_length=1, max_length=64)
    new_username: str = Field(min_length=1, max_length=64)
