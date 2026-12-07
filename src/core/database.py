"""
Database connection management and initialization for PerfientOS.
"""
from __future__ import annotations
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from core.config import AUTH_DB_PATH, BILLING_DB_PATH, CHAT_DB_PATH, DATA_DIR

DOC_DB_PATH = os.path.join(DATA_DIR, ".perfient", "documents.sqlite3")
MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def get_billing_db_path() -> str:
    """Resolve the active billing/router SQLite database path dynamically."""
    return os.environ.get("BILLING_DB_PATH") or BILLING_DB_PATH


def connect_chat_db(db_path: str = CHAT_DB_PATH) -> sqlite3.Connection:
    """Connect to SQLite database for chat histories and projects."""
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def connect_auth_db(db_path: str = AUTH_DB_PATH) -> sqlite3.Connection:
    """Connect to SQLite database for sessions, tokens, and 2FA credentials."""
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def connect_doc_db(db_path: str = DOC_DB_PATH) -> sqlite3.Connection:
    """Connect to SQLite database for document RAG and FTS5 full text search."""
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


class _ClosingConnection(sqlite3.Connection):
    """SQLite connection that commits/rolls back AND closes its handle on context exit."""

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            return super().__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.close()


def connect_billing_db(db_path: str | None = None, *, isolation_level: str | None = "") -> sqlite3.Connection:
    """Connect to SQLite database for Perfient Router models, credit ledger, and BYOK keys."""
    resolved = db_path or get_billing_db_path()
    parent = os.path.dirname(resolved)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(resolved, timeout=15, isolation_level=isolation_level, factory=_ClosingConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_billing_db(db_path: str | None = None) -> None:
    """Run versioned SQL migrations and seed default EU Perfient Router models idempotently."""
    from ai.model_registry import DEFAULT_ROUTER_MODELS

    conn = connect_billing_db(db_path, isolation_level=None)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        migration_files = sorted(MIGRATIONS_DIR.glob("*.sql")) if MIGRATIONS_DIR.is_dir() else []
        now_iso = datetime.now(timezone.utc).isoformat()
        for migration_file in migration_files:
            version = migration_file.name
            applied = conn.execute(
                "SELECT 1 FROM schema_migrations WHERE version = ?", (version,)
            ).fetchone()
            if applied:
                continue
            sql_script = migration_file.read_text(encoding="utf-8")
            conn.executescript(sql_script)
            conn.execute(
                "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (version, now_iso),
            )

        conn.execute("BEGIN IMMEDIATE")
        try:
            for model in DEFAULT_ROUTER_MODELS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO router_models (
                        id, display_name, provider, upstream_model_id, region_tag,
                        is_free, input_credit_rate, output_credit_rate, rate_limit_rpm,
                        enabled, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        model["id"],
                        model["display_name"],
                        model["provider"],
                        model["upstream_model_id"],
                        model["region_tag"],
                        1 if model["is_free"] else 0,
                        float(model["input_credit_rate"]),
                        float(model["output_credit_rate"]),
                        int(model["rate_limit_rpm"]),
                        1 if model.get("enabled", True) else 0,
                        now_iso,
                        now_iso,
                    ),
                )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()


def init_all_databases() -> None:
    """Initialize necessary tables across databases."""
    with connect_auth_db() as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS box_users (
                username TEXT PRIMARY KEY,
                created_at REAL NOT NULL,
                tfa_secret TEXT DEFAULT '',
                temp_2fa_secret TEXT DEFAULT '',
                tfa_enabled INTEGER NOT NULL DEFAULT 0,
                role TEXT NOT NULL DEFAULT 'Standard'
            )
        """)
        connection.execute("DELETE FROM box_users WHERE username = 'root'")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS app_launch_tickets (
                token_hash TEXT PRIMARY KEY,
                app_id TEXT NOT NULL,
                username TEXT NOT NULL,
                session_token TEXT NOT NULL DEFAULT '',
                expires_at REAL NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS app_access_tokens (
                token_hash TEXT PRIMARY KEY,
                app_id TEXT NOT NULL,
                username TEXT NOT NULL,
                session_token TEXT NOT NULL DEFAULT '',
                expires_at REAL NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS tfa_pending_logins (
                ticket TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL
            )
        """)

    with connect_chat_db() as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS chats (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                messages TEXT NOT NULL,
                project TEXT DEFAULT '',
                agent_id TEXT DEFAULT 'general'
            )
        """)
        try:
            connection.execute("ALTER TABLE chats ADD COLUMN agent_id TEXT DEFAULT 'general'")
        except Exception:
            pass

    with connect_doc_db() as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_path TEXT UNIQUE NOT NULL,
                relative_path TEXT NOT NULL,
                title TEXT NOT NULL,
                file_type TEXT NOT NULL,
                extracted_text TEXT NOT NULL,
                file_hash TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                last_modified REAL NOT NULL,
                indexed_at REAL NOT NULL,
                extractor TEXT NOT NULL,
                summary TEXT
            )
        """)
        connection.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
                file_path UNINDEXED,
                title,
                extracted_text,
                content='documents',
                content_rowid='id'
            )
        """)

    init_billing_db()
