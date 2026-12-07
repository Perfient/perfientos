-- Migration 001: Perfient Router Model Registry, Append-Only Credit Ledger, Concurrency Holds & Metadata Audit Log

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL
);

-- 1. Structured Perfient Model Registry
CREATE TABLE IF NOT EXISTS router_models (
    id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    provider TEXT NOT NULL CHECK (
        provider IN ('mistral-eu', 'scaleway-eu', 'azure-eu', 'vertex-eu', 'vllm-selfhosted')
    ),
    upstream_model_id TEXT NOT NULL,
    region_tag TEXT NOT NULL DEFAULT 'EU-Hosted',
    is_free INTEGER NOT NULL DEFAULT 0 CHECK (is_free IN (0, 1)),
    input_credit_rate REAL NOT NULL DEFAULT 0.0 CHECK (input_credit_rate >= 0.0),
    output_credit_rate REAL NOT NULL DEFAULT 0.0 CHECK (output_credit_rate >= 0.0),
    rate_limit_rpm INTEGER NOT NULL DEFAULT 60 CHECK (rate_limit_rpm > 0),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_router_models_enabled_provider
    ON router_models(enabled, provider);

-- 2. Append-Only Credit Ledger (non-expiring prepaid credits — no expiration column)
CREATE TABLE IF NOT EXISTS credit_ledger (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    order_id TEXT,
    request_id TEXT,
    delta_credits INTEGER NOT NULL,
    reason TEXT NOT NULL CHECK (
        reason IN ('purchase', 'usage', 'refund', 'adjustment')
    ),
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_credit_ledger_user_created
    ON credit_ledger(user_id, created_at DESC);

CREATE UNIQUE INDEX IF NOT EXISTS uq_credit_ledger_order_reason
    ON credit_ledger(order_id, reason)
    WHERE order_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_credit_ledger_request_reason
    ON credit_ledger(request_id, reason)
    WHERE request_id IS NOT NULL;

-- Enforce append-only immutability on credit_ledger
CREATE TRIGGER IF NOT EXISTS trg_credit_ledger_no_update
BEFORE UPDATE ON credit_ledger
BEGIN
    SELECT RAISE(ABORT, 'credit_ledger is append-only; updates are forbidden');
END;

CREATE TRIGGER IF NOT EXISTS trg_credit_ledger_no_delete
BEFORE DELETE ON credit_ledger
BEGIN
    SELECT RAISE(ABORT, 'credit_ledger is append-only; deletes are forbidden');
END;

-- 3. Atomic Concurrency Holds for in-flight paid inference
CREATE TABLE IF NOT EXISTS credit_holds (
    request_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    reserved_credits INTEGER NOT NULL CHECK (reserved_credits > 0),
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_credit_holds_user_expires
    ON credit_holds(user_id, expires_at);

-- 4. Metadata-Only Router Request Log (GDPR: strictly no prompt/completion payloads)
CREATE TABLE IF NOT EXISTS router_usage_metadata (
    request_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    model_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    region_tag TEXT NOT NULL,
    billing_mode TEXT NOT NULL DEFAULT 'router',
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    credit_delta INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_router_usage_metadata_user_created
    ON router_usage_metadata(user_id, created_at DESC);

-- 5. Encrypted per-user Bring Your Own Key (BYOK) provider credentials
CREATE TABLE IF NOT EXISTS user_provider_keys (
    user_id TEXT NOT NULL,
    provider TEXT NOT NULL CHECK (
        provider IN ('openai', 'anthropic', 'gemini', 'mistral', 'custom')
    ),
    encrypted_api_key TEXT NOT NULL,
    key_hint TEXT NOT NULL,
    base_url TEXT NOT NULL DEFAULT '',
    default_model TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, provider)
);
