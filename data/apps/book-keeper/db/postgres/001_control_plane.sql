-- Perfient Book Keeper — PostgreSQL 16 Control Plane Schema
-- Provides strict per-Mandant schema & role isolation for German Steuerkanzleien.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE SCHEMA IF NOT EXISTS bookkeeper_control;
REVOKE ALL ON SCHEMA bookkeeper_control FROM PUBLIC;

CREATE TABLE IF NOT EXISTS bookkeeper_control.kanzlei_config (
    config_id INTEGER PRIMARY KEY CHECK (config_id = 1),
    beraternummer TEXT NOT NULL DEFAULT '12345',
    kanzleiname TEXT NOT NULL DEFAULT 'Steuerkanzlei',
    vault_initialized BOOLEAN NOT NULL DEFAULT FALSE,
    tpm_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    kek_version INTEGER NOT NULL DEFAULT 1,
    sealed_kek_json TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS bookkeeper_control.mandanten (
    mandant_id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9][a-z0-9_]{1,40}$'),
    schema_name TEXT NOT NULL UNIQUE CHECK (schema_name ~ '^mandant_[a-z0-9_]{2,48}$'),
    db_role TEXT NOT NULL UNIQUE CHECK (db_role ~ '^role_mandant_[a-z0-9_]{2,48}$'),
    name TEXT NOT NULL,
    beraternummer TEXT NOT NULL,
    mandantennummer TEXT NOT NULL,
    chart_of_accounts TEXT NOT NULL CHECK (chart_of_accounts IN ('SKR03', 'SKR04')),
    accounting_method TEXT NOT NULL CHECK (accounting_method IN ('Bilanz', 'EUER')),
    fiscal_year_start_month INTEGER NOT NULL DEFAULT 1 CHECK (fiscal_year_start_month BETWEEN 1 AND 12),
    ustva_frequency TEXT NOT NULL DEFAULT 'monthly' CHECK (ustva_frequency IN ('monthly', 'quarterly', 'annual')),
    watch_folder TEXT,
    imap_account_id TEXT,
    wrapped_dek_b64 TEXT NOT NULL,
    dek_nonce_b64 TEXT NOT NULL,
    dek_version INTEGER NOT NULL DEFAULT 1,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS bookkeeper_control.advisor_roles (
    username TEXT PRIMARY KEY,
    role TEXT NOT NULL CHECK (role IN ('steuerberater', 'finanzbuchhalter', 'pruefer_readonly', 'mcp_agent')),
    full_name TEXT NOT NULL DEFAULT '',
    berater_qualification TEXT NOT NULL DEFAULT '',
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE OR REPLACE FUNCTION bookkeeper_control.provision_mandant_schema(p_slug TEXT, p_role TEXT)
RETURNS TEXT
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
DECLARE
    v_schema TEXT;
BEGIN
    IF p_slug !~ '^[a-z0-9][a-z0-9_]{1,40}$' THEN
        RAISE EXCEPTION 'Invalid mandant slug: %', p_slug;
    END IF;
    IF p_role !~ '^role_mandant_[a-z0-9_]{2,48}$' THEN
        RAISE EXCEPTION 'Invalid mandant db role: %', p_role;
    END IF;

    v_schema := 'mandant_' || p_slug;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = p_role) THEN
        EXECUTE format('CREATE ROLE %I NOLOGIN NOINHERIT', p_role);
    END IF;

    EXECUTE format('CREATE SCHEMA IF NOT EXISTS %I', v_schema);
    EXECUTE format('REVOKE ALL ON SCHEMA %I FROM PUBLIC', v_schema);
    EXECUTE format('GRANT USAGE, CREATE ON SCHEMA %I TO %I', v_schema, p_role);
    EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA %I GRANT SELECT, INSERT ON TABLES TO %I', v_schema, p_role);

    RETURN v_schema;
END;
$$;
