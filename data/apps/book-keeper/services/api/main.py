"""Standalone FastAPI microservice entrypoint for book-keeper-api container."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI

from book_keeper.service import BookKeeperService

app = FastAPI(title="Perfient Book Keeper API (Offline)", version="1.0.0")
service = BookKeeperService(
    base_dir=Path(os.environ.get("BOOKKEEPER_DATA_DIR", "/vault/state")),
    vault_root=Path(os.environ.get("BOOKKEEPER_VAULT_ROOT", "/vault")),
    watch_root=Path(os.environ.get("BOOKKEEPER_WATCH_ROOT", "/watch")),
    export_root=Path(os.environ.get("BOOKKEEPER_EXPORT_ROOT", "/exports")),
)


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "offline_only": True,
        "vault_initialized": service.key_manager.is_initialized(),
        "vault_unlocked": service.key_manager.is_unlocked(),
    }
