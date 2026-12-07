"""
Configuration and runtime settings for Perfient Watchdog Subsystem.
"""
from __future__ import annotations
import os
from pathlib import Path
from core.config import DATA_DIR

WATCHDOG_DIR = Path(os.environ.get("PERFIENT_WATCHDOG_DIR", str(Path(DATA_DIR) / ".perfient" / "watchdog"))).resolve()
WATCHDOG_DIR.mkdir(parents=True, exist_ok=True)

WATCHDOG_DB_PATH = str(WATCHDOG_DIR / "watchdog.sqlite3")

# Security keys & secrets
WATCHDOG_HMAC_SECRET = os.environ.get("PERFIENT_WATCHDOG_HMAC_SECRET", "perfient_watchdog_secret_tamper_evident_key_2026")

# Thresholds & Limits
DEFAULT_MAX_EXECUTION_TIME_SECONDS = int(os.environ.get("WATCHDOG_MAX_EXEC_SECONDS", "300"))
DEFAULT_MAX_TOOL_CALLS = int(os.environ.get("WATCHDOG_MAX_TOOL_CALLS", "50"))
MAX_RETRIES_THRESHOLD = int(os.environ.get("WATCHDOG_MAX_RETRIES", "5"))

# Scan configuration
AUTO_SCAN_ON_INSTALL = os.environ.get("WATCHDOG_AUTO_SCAN_INSTALL", "1").lower() in {"1", "true", "yes"}
FAIL_ON_CRITICAL_FINDINGS = os.environ.get("WATCHDOG_FAIL_ON_CRITICAL", "1").lower() in {"1", "true", "yes"}
