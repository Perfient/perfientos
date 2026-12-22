"""Offline document & e-invoice watch-folder ingestion worker (SMB/WebDAV/scanner drops)."""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path

from book_keeper.service import BookKeeperService

logging.basicConfig(level=logging.INFO, format="%(asctime)s [doc-worker] %(levelname)s %(message)s")
logger = logging.getLogger("book_keeper.doc_worker")


def run_once(service: BookKeeperService) -> int:
    if not service.key_manager.is_unlocked():
        return 0
    total = 0
    for mandant in service.list_mandanten():
        try:
            res = service.scan_watch_folder(mandant.mandant_id, actor="doc-worker")
            total += len(res.get("ingested", []))
        except Exception as exc:
            logger.warning("Doc watch scan failed for %s: %s", mandant.slug, exc)
    return total


def main() -> None:
    poll = max(5, int(os.environ.get("BOOKKEEPER_DOC_POLL_SECONDS", "30")))
    service = BookKeeperService(
        base_dir=Path(os.environ.get("BOOKKEEPER_DATA_DIR", "/vault/state")),
        vault_root=Path(os.environ.get("BOOKKEEPER_VAULT_ROOT", "/vault")),
        watch_root=Path(os.environ.get("BOOKKEEPER_WATCH_ROOT", "/watch/documents")),
    )
    logger.info("Document worker ready (offline_only=1, poll=%ss)", poll)
    while True:
        try:
            count = run_once(service)
            if count:
                logger.info("Ingested %d document(s) from watch folders.", count)
        except Exception as exc:
            logger.error("Doc worker cycle error: %s", exc)
        time.sleep(poll)


if __name__ == "__main__":
    main()
