"""
Perfient OS SDK: Storage & File Management for Apps.
"""
from __future__ import annotations

import os
from pathlib import Path
from core.config import DATA_DIR


class StorageService:
    def __init__(self, app_id: str):
        self.app_id = app_id
        base_dir = Path(DATA_DIR) if os.path.exists(DATA_DIR) else Path("data")
        self._app_storage = base_dir / "apps_data" / self.app_id
        self._app_storage.mkdir(parents=True, exist_ok=True)
        self._shared_dir = base_dir

    def get_app_dir(self) -> Path:
        """Return isolated storage directory dedicated to this app."""
        return self._app_storage

    def get_shared_dir(self) -> Path:
        """Return shared storage directory (requires storage permission)."""
        return self._shared_dir
