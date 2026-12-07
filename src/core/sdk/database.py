"""
Perfient OS SDK: Managed Database Connection for Apps.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from core.config import DATA_DIR


class DatabaseService:
    def __init__(self, app_id: str):
        self.app_id = app_id
        self._db_dir = Path(DATA_DIR) / ".perfient" if os.path.exists(DATA_DIR) else Path("data")
        self._db_dir.mkdir(parents=True, exist_ok=True)

    def get_connection(self, name: str | None = None) -> sqlite3.Connection:
        """Return a SQLite connection for the app with WAL mode enabled and Row factory."""
        filename = f"{self.app_id}_{name}.sqlite3" if name else f"{self.app_id}.sqlite3"
        db_path = self._db_dir / filename
        conn = sqlite3.connect(str(db_path), timeout=20)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.row_factory = sqlite3.Row
        return conn
