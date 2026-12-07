"""
Database connection management and initialization for PerfientOS.
"""
from __future__ import annotations
import os
import sqlite3
from pathlib import Path
from core.config import AUTH_DB_PATH, CHAT_DB_PATH, DATA_DIR

DOC_DB_PATH = os.path.join(DATA_DIR, ".perfient", "documents.sqlite3")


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
