"""Offline bank feed ingestion worker (FinTS 3.0, EBICS C52/C53/C54/STA/VMK, watch drops)."""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path

from book_keeper.service import BookKeeperService

logging.basicConfig(level=logging.INFO, format="%(asctime)s [bank-worker] %(levelname)s %(message)s")
logger = logging.getLogger("book_keeper.bank_worker")


def run_once(service: BookKeeperService, watch_root: Path) -> int:
    if not service.key_manager.is_unlocked():
        return 0
    processed = 0
    for mandant in service.list_mandanten():
        drop_dir = watch_root / mandant.slug
        if not drop_dir.is_dir():
            continue
        for fpath in sorted(drop_dir.iterdir()):
            if not fpath.is_file() or fpath.suffix.lower() not in {".xml", ".sta", ".mt940", ".ofx", ".qfx", ".csv", ".pdf"}:
                continue
            try:
                service.ingest_bank_statement(
                    mandant_id=mandant.mandant_id,
                    raw_bytes=fpath.read_bytes(),
                    filename=fpath.name,
                    source_channel="bank_watch_folder",
                    actor="bank-worker",
                    actor_role="mcp_agent",
                )
                done_dir = drop_dir / ".ingested"
                done_dir.mkdir(exist_ok=True)
                fpath.rename(done_dir / fpath.name)
                processed += 1
            except Exception as exc:
                logger.warning("Failed to ingest bank statement %s for %s: %s", fpath.name, mandant.slug, exc)
    return processed


def main() -> None:
    poll = max(5, int(os.environ.get("BOOKKEEPER_BANK_POLL_SECONDS", "300")))
    watch_root = Path(os.environ.get("BOOKKEEPER_WATCH_ROOT", "/watch/bank"))
    service = BookKeeperService(
        base_dir=Path(os.environ.get("BOOKKEEPER_DATA_DIR", "/vault/state")),
        vault_root=Path(os.environ.get("BOOKKEEPER_VAULT_ROOT", "/vault")),
        watch_root=watch_root,
    )
    logger.info("Bank worker ready (offline_only=1, poll=%ss, watch=%s)", poll, watch_root)
    while True:
        try:
            count = run_once(service, watch_root)
            if count:
                logger.info("Ingested %d bank statement file(s).", count)
        except Exception as exc:
            logger.error("Bank worker cycle error: %s", exc)
        time.sleep(poll)


if __name__ == "__main__":
    main()
