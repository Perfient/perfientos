-- Perfient Book Keeper — Per-Mandant Isolated PostgreSQL Schema Template
-- Render {{SCHEMA_NAME}} strictly after regex validation (^mandant_[a-z0-9_]{2,48}$).
-- Enforces GoBD immutability, append-only vault, hash-chained audit logs,
-- Festschreibung locking, and Generalumkehrbuchung reversal-only edits at DB level.

CREATE SCHEMA IF NOT EXISTS {{SCHEMA_NAME}};
REVOKE ALL ON SCHEMA {{SCHEMA_NAME}} FROM PUBLIC;

-- 1. Append-only GoBD Raw Document Vault
CREATE TABLE IF NOT EXISTS {{SCHEMA_NAME}}.gobd_vault_objects (
    object_id TEXT PRIMARY KEY,
    raw_sha256 TEXT NOT NULL UNIQUE CHECK (length(raw_sha256) = 64),
    source_channel TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    byte_size BIGINT NOT NULL CHECK (byte_size >= 0),
    encrypted_path TEXT NOT NULL,
    nonce_b64 TEXT NOT NULL,
    dek_version INTEGER NOT NULL DEFAULT 1,
    ingested_by TEXT NOT NULL,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE OR REPLACE FUNCTION {{SCHEMA_NAME}}.fn_gobd_vault_immutable()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'GoBD violation: raw vault objects are append-only and immutable';
END;
$$;

DROP TRIGGER IF EXISTS trg_gobd_vault_immutable ON {{SCHEMA_NAME}}.gobd_vault_objects;
CREATE TRIGGER trg_gobd_vault_immutable
    BEFORE UPDATE OR DELETE ON {{SCHEMA_NAME}}.gobd_vault_objects
    FOR EACH ROW EXECUTE FUNCTION {{SCHEMA_NAME}}.fn_gobd_vault_immutable();

-- 2. Canonical ISO 20022 CAMT v08 Bank Statements & Transactions
CREATE TABLE IF NOT EXISTS {{SCHEMA_NAME}}.bank_statements (
    statement_id TEXT PRIMARY KEY,
    vault_object_id TEXT NOT NULL REFERENCES {{SCHEMA_NAME}}.gobd_vault_objects(object_id),
    raw_sha256 TEXT NOT NULL,
    source_format TEXT NOT NULL,
    message_type TEXT NOT NULL,
    account_iban TEXT NOT NULL,
    statement_ref TEXT,
    currency TEXT NOT NULL DEFAULT 'EUR',
    opening_balance_cents BIGINT NOT NULL DEFAULT 0,
    closing_balance_cents BIGINT NOT NULL DEFAULT 0,
    statement_date DATE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS {{SCHEMA_NAME}}.documents (
    doc_id TEXT PRIMARY KEY,
    vault_object_id TEXT NOT NULL REFERENCES {{SCHEMA_NAME}}.gobd_vault_objects(object_id),
    raw_sha256 TEXT NOT NULL,
    source_channel TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    doc_format TEXT NOT NULL CHECK (doc_format IN ('zugferd', 'xrechnung_cii', 'xrechnung_ubl', 'pdf_ocr', 'image_ocr')),
    ocr_skipped BOOLEAN NOT NULL DEFAULT FALSE,
    en16931_valid BOOLEAN,
    br_de_valid BOOLEAN,
    pdf_xml_mismatch BOOLEAN NOT NULL DEFAULT FALSE,
    pdf_visible_gross_cents BIGINT,
    xml_gross_cents BIGINT,
    validation_issues_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    extracted_fields_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    field_confidences_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    overall_confidence NUMERIC(4, 3) NOT NULL DEFAULT 0.0,
    extracted_xml_vault_id TEXT REFERENCES {{SCHEMA_NAME}}.gobd_vault_objects(object_id),
    status TEXT NOT NULL DEFAULT 'ingested',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS {{SCHEMA_NAME}}.bank_transactions (
    tx_id TEXT PRIMARY KEY,
    statement_id TEXT NOT NULL REFERENCES {{SCHEMA_NAME}}.bank_statements(statement_id),
    booking_date DATE NOT NULL,
    value_date DATE NOT NULL,
    amount_cents BIGINT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'EUR',
    credit_debit TEXT NOT NULL CHECK (credit_debit IN ('CRDT', 'DBIT')),
    bank_tx_code TEXT,
    return_reason_code TEXT,
    return_additional_info TEXT,
    counterparty_name TEXT,
    counterparty_iban TEXT,
    remittance_unstructured TEXT,
    remittance_structured_ref TEXT,
    mcc TEXT,
    matched_document_id TEXT REFERENCES {{SCHEMA_NAME}}.documents(doc_id),
    matched_entry_id TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 3. Versioned Deterministic Pre-Booking Rules
CREATE TABLE IF NOT EXISTS {{SCHEMA_NAME}}.prebooking_rules (
    rule_id TEXT PRIMARY KEY,
    rule_family_id TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    priority INTEGER NOT NULL DEFAULT 100,
    match_iban TEXT,
    match_vendor TEXT,
    match_vat_id TEXT,
    match_mcc TEXT,
    match_pattern TEXT,
    match_return_code TEXT,
    debit_account TEXT NOT NULL,
    credit_account TEXT NOT NULL,
    datev_tax_key TEXT NOT NULL DEFAULT '0',
    booking_text_template TEXT,
    created_by TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('manual', 'advisor_override', 'seeded_mcc')),
    superseded_by_rule_id TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (rule_family_id, version)
);

-- 4. Posting Batches (Buchungsstapel) with Festschreibung Locking
CREATE TABLE IF NOT EXISTS {{SCHEMA_NAME}}.posting_batches (
    batch_id TEXT PRIMARY KEY,
    period_year INTEGER NOT NULL,
    period_month INTEGER NOT NULL CHECK (period_month BETWEEN 1 AND 12),
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    ustva_deadline DATE NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'locked')),
    locked_by TEXT,
    locked_by_role TEXT,
    locked_at TIMESTAMPTZ,
    batch_hash TEXT,
    prev_batch_hash TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE OR REPLACE FUNCTION {{SCHEMA_NAME}}.fn_posting_batch_locked_immutable()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status = 'locked' THEN
        RAISE EXCEPTION 'GoBD violation: Festgeschriebener Buchungsstapel ist unveränderlich';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$;

DROP TRIGGER IF EXISTS trg_posting_batch_locked_immutable ON {{SCHEMA_NAME}}.posting_batches;
CREATE TRIGGER trg_posting_batch_locked_immutable
    BEFORE UPDATE OR DELETE ON {{SCHEMA_NAME}}.posting_batches
    FOR EACH ROW EXECUTE FUNCTION {{SCHEMA_NAME}}.fn_posting_batch_locked_immutable();

-- 5. Journal Entries & Lines (Reversal-only once locked)
CREATE TABLE IF NOT EXISTS {{SCHEMA_NAME}}.journal_entries (
    entry_id TEXT PRIMARY KEY,
    posting_batch_id TEXT NOT NULL REFERENCES {{SCHEMA_NAME}}.posting_batches(batch_id),
    posting_number BIGINT,
    entry_date DATE NOT NULL,
    document_id TEXT REFERENCES {{SCHEMA_NAME}}.documents(doc_id),
    document_sha256 TEXT,
    bank_tx_id TEXT REFERENCES {{SCHEMA_NAME}}.bank_transactions(tx_id),
    booking_text TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'EUR',
    gross_amount_cents BIGINT NOT NULL,
    net_amount_cents BIGINT NOT NULL,
    vat_amount_cents BIGINT NOT NULL,
    vat_rate NUMERIC(5, 2) NOT NULL DEFAULT 0.00,
    datev_tax_key TEXT NOT NULL DEFAULT '0',
    debit_account TEXT NOT NULL,
    credit_account TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending_approval'
        CHECK (status IN ('pending_approval', 'approved', 'rejected', 'locked')),
    proposal_source TEXT NOT NULL
        CHECK (proposal_source IN ('mandant_rule', 'mcc_rule', 'local_llm', 'manual', 'mcp_draft', 'reversal')),
    rule_id TEXT,
    confidence NUMERIC(4, 3) NOT NULL DEFAULT 0.0,
    requires_mismatch_review BOOLEAN NOT NULL DEFAULT FALSE,
    is_locked BOOLEAN NOT NULL DEFAULT FALSE,
    is_reversal BOOLEAN NOT NULL DEFAULT FALSE,
    reverses_entry_id TEXT REFERENCES {{SCHEMA_NAME}}.journal_entries(entry_id),
    reversal_reason TEXT,
    proposed_by TEXT NOT NULL,
    approved_by TEXT,
    approved_by_role TEXT,
    approved_at TIMESTAMPTZ,
    locked_at TIMESTAMPTZ,
    prev_entry_hash TEXT,
    entry_hash TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_reversal_requires_link_and_reason CHECK (
        NOT is_reversal OR (reverses_entry_id IS NOT NULL AND length(trim(coalesce(reversal_reason, ''))) > 0)
    )
);

CREATE TABLE IF NOT EXISTS {{SCHEMA_NAME}}.journal_entry_lines (
    line_id TEXT PRIMARY KEY,
    entry_id TEXT NOT NULL REFERENCES {{SCHEMA_NAME}}.journal_entries(entry_id),
    line_no INTEGER NOT NULL,
    account TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('S', 'H')),
    amount_cents BIGINT NOT NULL CHECK (amount_cents >= 0),
    datev_tax_key TEXT NOT NULL DEFAULT '0',
    description TEXT NOT NULL DEFAULT '',
    UNIQUE (entry_id, line_no)
);

CREATE OR REPLACE FUNCTION {{SCHEMA_NAME}}.fn_journal_entry_locked_immutable()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    v_batch_status TEXT;
BEGIN
    SELECT status INTO v_batch_status
    FROM {{SCHEMA_NAME}}.posting_batches
    WHERE batch_id = OLD.posting_batch_id;

    IF OLD.is_locked = TRUE OR v_batch_status = 'locked' THEN
        RAISE EXCEPTION 'GoBD violation: locked journal entry is immutable; use Generalumkehrbuchung reversal entry';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$;

DROP TRIGGER IF EXISTS trg_journal_entry_locked_immutable ON {{SCHEMA_NAME}}.journal_entries;
CREATE TRIGGER trg_journal_entry_locked_immutable
    BEFORE UPDATE OR DELETE ON {{SCHEMA_NAME}}.journal_entries
    FOR EACH ROW EXECUTE FUNCTION {{SCHEMA_NAME}}.fn_journal_entry_locked_immutable();

CREATE OR REPLACE FUNCTION {{SCHEMA_NAME}}.fn_journal_line_locked_immutable()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    v_entry_locked BOOLEAN;
BEGIN
    SELECT is_locked INTO v_entry_locked
    FROM {{SCHEMA_NAME}}.journal_entries
    WHERE entry_id = OLD.entry_id;

    IF COALESCE(v_entry_locked, FALSE) = TRUE THEN
        RAISE EXCEPTION 'GoBD violation: lines of a locked journal entry are immutable';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$;

DROP TRIGGER IF EXISTS trg_journal_line_locked_immutable ON {{SCHEMA_NAME}}.journal_entry_lines;
CREATE TRIGGER trg_journal_line_locked_immutable
    BEFORE UPDATE OR DELETE ON {{SCHEMA_NAME}}.journal_entry_lines
    FOR EACH ROW EXECUTE FUNCTION {{SCHEMA_NAME}}.fn_journal_line_locked_immutable();

-- 6. Hash-Chained Append-Only Audit Events
CREATE TABLE IF NOT EXISTS {{SCHEMA_NAME}}.audit_events (
    seq_no BIGSERIAL PRIMARY KEY,
    event_id TEXT NOT NULL UNIQUE,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    actor TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    prev_hash TEXT NOT NULL,
    event_hash TEXT NOT NULL
);

CREATE OR REPLACE FUNCTION {{SCHEMA_NAME}}.fn_audit_events_immutable()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'GoBD violation: audit_events is append-only and immutable';
END;
$$;

DROP TRIGGER IF EXISTS trg_audit_events_immutable ON {{SCHEMA_NAME}}.audit_events;
CREATE TRIGGER trg_audit_events_immutable
    BEFORE UPDATE OR DELETE ON {{SCHEMA_NAME}}.audit_events
    FOR EACH ROW EXECUTE FUNCTION {{SCHEMA_NAME}}.fn_audit_events_immutable();
