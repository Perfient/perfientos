"""
Perfient OS App Developer SDK.

Provides high-level, decoupled services for App Packages:
- sdk.auth: Session validation, user identification, and permission checks.
- sdk.ai: Local LLM completions, embeddings, and automatic frontier cloud fallback.
- sdk.database: Managed, app-scoped SQLite connections with WAL mode.
- sdk.storage: Isolated app storage and permissions-checked shared storage.
- sdk.settings: Read box-level settings and configuration.
"""
from __future__ import annotations

from core.sdk.ai import AIService
from core.sdk.auth import AuthService
from core.sdk.database import DatabaseService
from core.sdk.settings import SettingsService
from core.sdk.storage import StorageService


class PerfientSDK:
    """Unified SDK entrypoint for a PerfientOS App Package."""

    def __init__(self, app_id: str):
        self.app_id = app_id
        self.auth = AuthService(app_id)
        self.ai = AIService(app_id)
        self.database = DatabaseService(app_id)
        self.storage = StorageService(app_id)
        self.settings = SettingsService(app_id)


def get_sdk(app_id: str) -> PerfientSDK:
    """Factory helper to obtain an SDK instance for a specific app_id."""
    return PerfientSDK(app_id)
