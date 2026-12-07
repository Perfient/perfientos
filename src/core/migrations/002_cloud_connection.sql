-- Migration 002: Local Encrypted Opt-In Perfient Cloud Connection

CREATE TABLE IF NOT EXISTS cloud_connection (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    cloud_url TEXT NOT NULL,
    account_id TEXT NOT NULL,
    encrypted_api_key TEXT NOT NULL,
    key_hint TEXT NOT NULL,
    connected_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
