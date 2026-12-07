"""
Perfient OS SDK: Authentication & Session Services for Apps.
"""
from __future__ import annotations

import logging
from typing import Optional
from fastapi import HTTPException, Request

from core.database import connect_auth_db

logger = logging.getLogger("perfient.sdk.auth")


class AuthService:
    def __init__(self, app_id: str):
        self.app_id = app_id

    def get_token(self, request: Request) -> Optional[str]:
        token = request.cookies.get("perfient_session")
        if not token:
            auth_header = request.headers.get("authorization", "")
            if auth_header.startswith("Bearer "):
                token = auth_header[7:].strip()
        return token

    def get_user(self, request: Request) -> Optional[str]:
        token = self.get_token(request)
        if not token:
            return None
        try:
            with connect_auth_db() as conn:
                row = conn.execute(
                    "SELECT username, expires_at FROM sessions WHERE token = ?", (token,)
                ).fetchone()
                if not row:
                    return None
                return row["username"]
        except Exception as exc:
            logger.warning(f"[{self.app_id}] Error verifying user session: {exc}")
            return None

    def require_user(self, request: Request) -> str:
        # Respect server._require_app_hub_session if present or patched
        try:
            import server
            if hasattr(server, "_require_app_hub_session"):
                return server._require_app_hub_session(request)
        except Exception:
            pass

        user = self.get_user(request)
        if not user:
            raise HTTPException(status_code=401, detail="Authentication required.")
        return user
