"""Per-Mandant isolated ledger store with DB-level GoBD immutability triggers & SHA-256 hash chaining.

In-process runtime uses one isolated SQLite WAL database per Mandant mirroring the PostgreSQL 16
schema template (`db/postgres/002_mandant_schema_template.sql`). Identical BEFORE UPDATE / BEFORE
DELETE triggers block any mutation of raw vault objects, audit logs, and Festschreibung-locked
batches, journal entries, and journal lines.
"""
from __future__ import annotations

import calendar
import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from book_keeper.models import (
    AuditEvent,
    CanonicalBankStatement,
    CanonicalBankTransaction,
    DocumentRecord,
    GoBDError,
    JournalEntry,
    JournalEntryLine,
    Mandant,
    PostingBatch,
    PrebookingRule,
    ValidationIssue,
    VaultObject,
)
from book_keeper.postgres_ddl import validate_mandant_identifiers

GENESIS_HASH = "0" * 64


def compute_ustva_deadline(year: int, month: int) -> date:
    """Compute GoBD Festschreibung / UStVA deadline: end of the following calendar month."""
    if month == 12:
        next_year, next_month = year + 1, 1
    else:
        next_year, next_month = year, month + 1
    last_day = calendar.monthrange(next_year, next_month)[1]
    return date(next_year, next_month, last_day)


def _canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _compute_audit_hash(
    prev_hash: str,
    event_id: str,
    occurred_at: str,
    actor: str,
    actor_role: str,
    action: str,
    entity_type: str,
    entity_id: str,
    payload_json: str,
) -> str:
    raw = "|".join(
        [prev_hash, event_id, occurred_at, actor, actor_role, action, entity_type, entity_id, payload_json]
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _compute_entry_hash(prev_hash: str, entry: dict[str, Any], lines: list[dict[str, Any]]) -> str:
    canonical_lines = [
        {"line_no": ln["line_no"], "account": ln["account"], "side": ln["side"], "amount_cents": ln["amount_cents"], "datev_tax_key": ln["datev_tax_key"]}
        for ln in sorted(lines, key=lambda x: x["line_no"])
    ]
    payload = {
        "entry_id": entry["entry_id"],
        "posting_batch_id": entry["posting_batch_id"],
        "posting_number": entry["posting_number"],
        "entry_date": entry["entry_date"],
        "document_sha256": entry["document_sha256"] or "",
        "gross_amount_cents": entry["gross_amount_cents"],
        "net_amount_cents": entry["net_amount_cents"],
        "vat_amount_cents": entry["vat_amount_cents"],
        "datev_tax_key": entry["datev_tax_key"],
        "debit_account": entry["debit_account"],
        "credit_account": entry["credit_account"],
        "is_reversal": bool(entry["is_reversal"]),
        "reverses_entry_id": entry["reverses_entry_id"] or "",
        "lines": canonical_lines,
    }
    raw = f"{prev_hash}|{_canonical_json(payload)}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


_CONTROL_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS kanzlei_config (
    config_id INTEGER PRIMARY KEY CHECK (config_id = 1),
    beraternummer TEXT NOT NULL DEFAULT '12345',
    kanzleiname TEXT NOT NULL DEFAULT 'Steuerkanzlei',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mandanten (
    mandant_id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    schema_name TEXT NOT NULL UNIQUE,
    db_role TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    beraternummer TEXT NOT NULL,
    mandantennummer TEXT NOT NULL,
    chart_of_accounts TEXT NOT NULL CHECK (chart_of_accounts IN ('SKR03', 'SKR04')),
    accounting_method TEXT NOT NULL CHECK (accounting_method IN ('Bilanz', 'EUER')),
    fiscal_year_start_month INTEGER NOT NULL DEFAULT 1,
    ustva_frequency TEXT NOT NULL DEFAULT 'monthly',
    watch_folder TEXT,
    watch_folders_json TEXT NOT NULL DEFAULT '[]',
    imap_account_id TEXT,
    imap_folder TEXT NOT NULL DEFAULT 'INBOX',
    wrapped_dek_b64 TEXT NOT NULL,
    dek_nonce_b64 TEXT NOT NULL,
    dek_version INTEGER NOT NULL DEFAULT 1,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bank_connections (
    connection_id TEXT PRIMARY KEY,
    mandant_id TEXT NOT NULL,
    protocol TEXT NOT NULL CHECK (protocol IN ('fints', 'ebics')),
    label TEXT NOT NULL,
    endpoint_url TEXT NOT NULL,
    bank_code TEXT NOT NULL DEFAULT '',
    user_id TEXT NOT NULL DEFAULT '',
    partner_id TEXT NOT NULL DEFAULT '',
    host_id TEXT NOT NULL DEFAULT '',
    iban TEXT NOT NULL DEFAULT '',
    secret_key_ref TEXT NOT NULL,
    last_sync_at TEXT,
    last_sync_status TEXT,
    created_at TEXT NOT NULL
);
"""

_MANDANT_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS gobd_vault_objects (
    object_id TEXT PRIMARY KEY,
    raw_sha256 TEXT NOT NULL UNIQUE CHECK (length(raw_sha256) = 64),
    source_channel TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    byte_size INTEGER NOT NULL CHECK (byte_size >= 0),
    encrypted_path TEXT NOT NULL,
    nonce_b64 TEXT NOT NULL,
    dek_version INTEGER NOT NULL DEFAULT 1,
    ingested_by TEXT NOT NULL,
    ingested_at TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS trg_gobd_vault_no_update
BEFORE UPDATE ON gobd_vault_objects
BEGIN
    SELECT RAISE(ABORT, 'GoBD violation: raw vault objects are append-only and immutable');
END;

CREATE TRIGGER IF NOT EXISTS trg_gobd_vault_no_delete
BEFORE DELETE ON gobd_vault_objects
BEGIN
    SELECT RAISE(ABORT, 'GoBD violation: raw vault objects are append-only and immutable');
END;

CREATE TABLE IF NOT EXISTS bank_statements (
    statement_id TEXT PRIMARY KEY,
    vault_object_id TEXT NOT NULL REFERENCES gobd_vault_objects(object_id),
    raw_sha256 TEXT NOT NULL,
    source_format TEXT NOT NULL,
    message_type TEXT NOT NULL,
    account_iban TEXT NOT NULL,
    statement_ref TEXT NOT NULL DEFAULT '',
    currency TEXT NOT NULL DEFAULT 'EUR',
    opening_balance_cents INTEGER NOT NULL DEFAULT 0,
    closing_balance_cents INTEGER NOT NULL DEFAULT 0,
    statement_date TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    vault_object_id TEXT NOT NULL REFERENCES gobd_vault_objects(object_id),
    raw_sha256 TEXT NOT NULL,
    source_channel TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    doc_format TEXT NOT NULL CHECK (doc_format IN ('zugferd', 'xrechnung_cii', 'xrechnung_ubl', 'pdf_ocr', 'image_ocr')),
    ocr_skipped INTEGER NOT NULL DEFAULT 0,
    en16931_valid INTEGER,
    br_de_valid INTEGER,
    pdf_xml_mismatch INTEGER NOT NULL DEFAULT 0,
    pdf_visible_gross_cents INTEGER,
    xml_gross_cents INTEGER,
    validation_issues_json TEXT NOT NULL DEFAULT '[]',
    extracted_fields_json TEXT NOT NULL DEFAULT '{}',
    field_confidences_json TEXT NOT NULL DEFAULT '{}',
    overall_confidence REAL NOT NULL DEFAULT 0.0,
    extracted_xml_vault_id TEXT REFERENCES gobd_vault_objects(object_id),
    status TEXT NOT NULL DEFAULT 'ingested',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bank_transactions (
    tx_id TEXT PRIMARY KEY,
    statement_id TEXT NOT NULL REFERENCES bank_statements(statement_id),
    booking_date TEXT NOT NULL,
    value_date TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    currency TEXT NOT NULL DEFAULT 'EUR',
    credit_debit TEXT NOT NULL CHECK (credit_debit IN ('CRDT', 'DBIT')),
    bank_tx_code TEXT,
    return_reason_code TEXT,
    return_additional_info TEXT,
    counterparty_name TEXT NOT NULL DEFAULT '',
    counterparty_iban TEXT NOT NULL DEFAULT '',
    remittance_unstructured TEXT NOT NULL DEFAULT '',
    remittance_structured_ref TEXT NOT NULL DEFAULT '',
    mcc TEXT,
    matched_document_id TEXT REFERENCES documents(doc_id),
    matched_entry_id TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prebooking_rules (
    rule_id TEXT PRIMARY KEY,
    rule_family_id TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    is_active INTEGER NOT NULL DEFAULT 1,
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
    booking_text_template TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('manual', 'advisor_override', 'seeded_mcc')),
    superseded_by_rule_id TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (rule_family_id, version)
);

CREATE TABLE IF NOT EXISTS posting_batches (
    batch_id TEXT PRIMARY KEY,
    period_year INTEGER NOT NULL,
    period_month INTEGER NOT NULL CHECK (period_month BETWEEN 1 AND 12),
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    ustva_deadline TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'locked')),
    locked_by TEXT,
    locked_by_role TEXT,
    locked_at TEXT,
    batch_hash TEXT,
    prev_batch_hash TEXT,
    created_at TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS trg_batch_locked_no_update
BEFORE UPDATE ON posting_batches
WHEN OLD.status = 'locked'
BEGIN
    SELECT RAISE(ABORT, 'GoBD violation: Festgeschriebener Buchungsstapel ist unveränderlich');
END;

CREATE TRIGGER IF NOT EXISTS trg_batch_locked_no_delete
BEFORE DELETE ON posting_batches
WHEN OLD.status = 'locked'
BEGIN
    SELECT RAISE(ABORT, 'GoBD violation: Festgeschriebener Buchungsstapel ist unveränderlich');
END;

CREATE TABLE IF NOT EXISTS journal_entries (
    entry_id TEXT PRIMARY KEY,
    posting_batch_id TEXT NOT NULL REFERENCES posting_batches(batch_id),
    posting_number INTEGER,
    entry_date TEXT NOT NULL,
    document_id TEXT REFERENCES documents(doc_id),
    document_sha256 TEXT,
    bank_tx_id TEXT REFERENCES bank_transactions(tx_id),
    booking_text TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'EUR',
    gross_amount_cents INTEGER NOT NULL,
    net_amount_cents INTEGER NOT NULL,
    vat_amount_cents INTEGER NOT NULL,
    vat_rate REAL NOT NULL DEFAULT 0.0,
    datev_tax_key TEXT NOT NULL DEFAULT '0',
    debit_account TEXT NOT NULL,
    credit_account TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending_approval'
        CHECK (status IN ('pending_approval', 'approved', 'rejected', 'locked')),
    proposal_source TEXT NOT NULL
        CHECK (proposal_source IN ('mandant_rule', 'mcc_rule', 'local_llm', 'manual', 'mcp_draft', 'reversal')),
    rule_id TEXT,
    confidence REAL NOT NULL DEFAULT 0.0,
    requires_mismatch_review INTEGER NOT NULL DEFAULT 0,
    is_locked INTEGER NOT NULL DEFAULT 0,
    is_reversal INTEGER NOT NULL DEFAULT 0,
    reverses_entry_id TEXT REFERENCES journal_entries(entry_id),
    reversal_reason TEXT,
    proposed_by TEXT NOT NULL,
    approved_by TEXT,
    approved_by_role TEXT,
    approved_at TEXT,
    locked_at TEXT,
    prev_entry_hash TEXT,
    entry_hash TEXT,
    created_at TEXT NOT NULL,
    CHECK (is_reversal = 0 OR (reverses_entry_id IS NOT NULL AND length(trim(coalesce(reversal_reason, ''))) > 0))
);

CREATE TABLE IF NOT EXISTS journal_entry_lines (
    line_id TEXT PRIMARY KEY,
    entry_id TEXT NOT NULL REFERENCES journal_entries(entry_id),
    line_no INTEGER NOT NULL,
    account TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('S', 'H')),
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    datev_tax_key TEXT NOT NULL DEFAULT '0',
    description TEXT NOT NULL DEFAULT '',
    UNIQUE (entry_id, line_no)
);

CREATE TRIGGER IF NOT EXISTS trg_journal_entry_locked_no_update
BEFORE UPDATE ON journal_entries
WHEN OLD.is_locked = 1 OR (SELECT status FROM posting_batches WHERE batch_id = OLD.posting_batch_id) = 'locked'
BEGIN
    SELECT RAISE(ABORT, 'GoBD violation: locked journal entry is immutable; use Generalumkehrbuchung reversal entry');
END;

CREATE TRIGGER IF NOT EXISTS trg_journal_entry_locked_no_delete
BEFORE DELETE ON journal_entries
WHEN OLD.is_locked = 1 OR (SELECT status FROM posting_batches WHERE batch_id = OLD.posting_batch_id) = 'locked'
BEGIN
    SELECT RAISE(ABORT, 'GoBD violation: locked journal entry is immutable; use Generalumkehrbuchung reversal entry');
END;

CREATE TRIGGER IF NOT EXISTS trg_journal_line_locked_no_update
BEFORE UPDATE ON journal_entry_lines
WHEN (SELECT is_locked FROM journal_entries WHERE entry_id = OLD.entry_id) = 1
BEGIN
    SELECT RAISE(ABORT, 'GoBD violation: lines of a locked journal entry are immutable');
END;

CREATE TRIGGER IF NOT EXISTS trg_journal_line_locked_no_delete
BEFORE DELETE ON journal_entry_lines
WHEN (SELECT is_locked FROM journal_entries WHERE entry_id = OLD.entry_id) = 1
BEGIN
    SELECT RAISE(ABORT, 'GoBD violation: lines of a locked journal entry are immutable');
END;

CREATE TABLE IF NOT EXISTS audit_events (
    seq_no INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    occurred_at TEXT NOT NULL,
    actor TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    prev_hash TEXT NOT NULL,
    event_hash TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS trg_audit_events_no_update
BEFORE UPDATE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'GoBD violation: audit_events is append-only and immutable');
END;

CREATE TRIGGER IF NOT EXISTS trg_audit_events_no_delete
BEFORE DELETE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'GoBD violation: audit_events is append-only and immutable');
END;
"""


class LedgerStore:
    """Manages control-plane metadata and strictly isolated per-Mandant ledger databases."""

    def __init__(self, base_dir: Path):
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.control_db_path = self.base_dir / "control_plane.sqlite3"
        self._init_control_db()

    @contextmanager
    def _control_conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.control_db_path), timeout=20)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def mandant_db_path(self, mandant_id: str) -> Path:
        return self.base_dir / "mandanten" / mandant_id / "ledger.sqlite3"

    @contextmanager
    def mandant_conn(self, mandant_id: str) -> Iterator[sqlite3.Connection]:
        db_path = self.mandant_db_path(mandant_id)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), timeout=20)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_control_db(self) -> None:
        with self._control_conn() as conn:
            conn.executescript(_CONTROL_SCHEMA_SQL)
            existing_cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(mandanten)").fetchall()
            }
            if "watch_folders_json" not in existing_cols:
                conn.execute("ALTER TABLE mandanten ADD COLUMN watch_folders_json TEXT NOT NULL DEFAULT '[]'")
            if "imap_folder" not in existing_cols:
                conn.execute("ALTER TABLE mandanten ADD COLUMN imap_folder TEXT NOT NULL DEFAULT 'INBOX'")

    def _init_mandant_db(self, mandant_id: str) -> None:
        with self.mandant_conn(mandant_id) as conn:
            conn.executescript(_MANDANT_SCHEMA_SQL)

    # ------------------------------------------------------------------
    # Mandanten (Control Plane)
    # ------------------------------------------------------------------

    def create_mandant(
        self,
        *,
        slug: str,
        name: str,
        beraternummer: str,
        mandantennummer: str,
        chart_of_accounts: str,
        accounting_method: str,
        fiscal_year_start_month: int,
        ustva_frequency: str,
        watch_folder: str | None,
        imap_account_id: str | None,
        wrapped_dek_b64: str,
        dek_nonce_b64: str,
        dek_version: int = 1,
        mandant_id: str | None = None,
        watch_folders: list[str] | None = None,
        imap_folder: str = "INBOX",
    ) -> Mandant:
        norm_slug = slug.strip().lower().replace("-", "_")
        schema_name, db_role = validate_mandant_identifiers(norm_slug)
        mid = mandant_id or f"m_{norm_slug}_{uuid.uuid4().hex[:6]}"
        now = datetime.now(timezone.utc).isoformat()
        folders_list = [f.strip() for f in (watch_folders or []) if f and f.strip()]
        if not folders_list and watch_folder:
            folders_list = [watch_folder]
        primary_watch = folders_list[0] if folders_list else watch_folder
        norm_imap_folder = (imap_folder or "INBOX").strip() or "INBOX"
        with self._control_conn() as conn:
            conn.execute(
                """
                INSERT INTO mandanten (
                    mandant_id, slug, schema_name, db_role, name, beraternummer, mandantennummer,
                    chart_of_accounts, accounting_method, fiscal_year_start_month, ustva_frequency,
                    watch_folder, watch_folders_json, imap_account_id, imap_folder,
                    wrapped_dek_b64, dek_nonce_b64, dek_version, active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    mid,
                    norm_slug,
                    schema_name,
                    db_role,
                    name.strip(),
                    str(beraternummer).strip(),
                    str(mandantennummer).strip(),
                    chart_of_accounts,
                    accounting_method,
                    fiscal_year_start_month,
                    ustva_frequency,
                    primary_watch,
                    json.dumps(folders_list, ensure_ascii=False),
                    imap_account_id,
                    norm_imap_folder,
                    wrapped_dek_b64,
                    dek_nonce_b64,
                    dek_version,
                    now,
                ),
            )
        self._init_mandant_db(mid)
        return Mandant(
            mandant_id=mid,
            slug=norm_slug,
            schema_name=schema_name,
            db_role=db_role,
            name=name.strip(),
            beraternummer=str(beraternummer).strip(),
            mandantennummer=str(mandantennummer).strip(),
            chart_of_accounts=chart_of_accounts,  # type: ignore[arg-type]
            accounting_method=accounting_method,  # type: ignore[arg-type]
            fiscal_year_start_month=fiscal_year_start_month,
            ustva_frequency=ustva_frequency,  # type: ignore[arg-type]
            watch_folder=primary_watch,
            watch_folders=folders_list,
            imap_account_id=imap_account_id,
            imap_folder=norm_imap_folder,
            dek_version=dek_version,
            active=True,
            created_at=now,
        )

    def update_mandant_ingestion_config(
        self,
        mandant_id: str,
        *,
        watch_folders: list[str],
        imap_account_id: str | None,
        imap_folder: str = "INBOX",
    ) -> Mandant:
        clean_folders = [f.strip() for f in watch_folders if f and f.strip()]
        primary = clean_folders[0] if clean_folders else None
        norm_imap_id = imap_account_id.strip() if imap_account_id and imap_account_id.strip() else None
        norm_imap_folder = (imap_folder or "INBOX").strip() or "INBOX"
        with self._control_conn() as conn:
            cur = conn.execute(
                """
                UPDATE mandanten
                SET watch_folder = ?, watch_folders_json = ?, imap_account_id = ?, imap_folder = ?
                WHERE mandant_id = ?
                """,
                (primary, json.dumps(clean_folders, ensure_ascii=False), norm_imap_id, norm_imap_folder, mandant_id),
            )
            if cur.rowcount == 0:
                raise FileNotFoundError(f"Mandant '{mandant_id}' not found.")
            row = conn.execute("SELECT * FROM mandanten WHERE mandant_id = ?", (mandant_id,)).fetchone()
        return self._row_to_mandant(row)

    def list_mandanten(self) -> list[Mandant]:
        with self._control_conn() as conn:
            rows = conn.execute("SELECT * FROM mandanten WHERE active = 1 ORDER BY created_at ASC").fetchall()
        return [self._row_to_mandant(r) for r in rows]

    def get_mandant(self, mandant_id: str) -> Mandant | None:
        with self._control_conn() as conn:
            row = conn.execute("SELECT * FROM mandanten WHERE mandant_id = ?", (mandant_id,)).fetchone()
        return self._row_to_mandant(row) if row else None

    def get_mandant_dek_envelope(self, mandant_id: str) -> tuple[str, str, int]:
        with self._control_conn() as conn:
            row = conn.execute(
                "SELECT wrapped_dek_b64, dek_nonce_b64, dek_version FROM mandanten WHERE mandant_id = ?",
                (mandant_id,),
            ).fetchone()
        if not row:
            raise FileNotFoundError(f"Mandant '{mandant_id}' not found.")
        return str(row["wrapped_dek_b64"]), str(row["dek_nonce_b64"]), int(row["dek_version"])

    @staticmethod
    def _row_to_mandant(row: sqlite3.Row) -> Mandant:
        keys = set(row.keys())
        raw_wf_json = row["watch_folders_json"] if "watch_folders_json" in keys else "[]"
        try:
            parsed_wf = json.loads(raw_wf_json or "[]")
            watch_folders = [str(p).strip() for p in parsed_wf if str(p).strip()] if isinstance(parsed_wf, list) else []
        except Exception:
            watch_folders = []
        if not watch_folders and row["watch_folder"]:
            watch_folders = [str(row["watch_folder"])]
        imap_folder = str(row["imap_folder"] or "INBOX") if "imap_folder" in keys else "INBOX"
        return Mandant(
            mandant_id=row["mandant_id"],
            slug=row["slug"],
            schema_name=row["schema_name"],
            db_role=row["db_role"],
            name=row["name"],
            beraternummer=row["beraternummer"],
            mandantennummer=row["mandantennummer"],
            chart_of_accounts=row["chart_of_accounts"],
            accounting_method=row["accounting_method"],
            fiscal_year_start_month=int(row["fiscal_year_start_month"]),
            ustva_frequency=row["ustva_frequency"],
            watch_folder=row["watch_folder"],
            watch_folders=watch_folders,
            imap_account_id=row["imap_account_id"],
            imap_folder=imap_folder,
            dek_version=int(row["dek_version"]),
            active=bool(row["active"]),
            created_at=row["created_at"],
        )

    # ------------------------------------------------------------------
    # Bank Connections (Control Plane; secrets stored in PerfientOS secrets_store)
    # ------------------------------------------------------------------

    def save_bank_connection(self, record: dict[str, Any]) -> dict[str, Any]:
        cid = record.get("connection_id") or f"bc_{uuid.uuid4().hex[:12]}"
        now = datetime.now(timezone.utc).isoformat()
        with self._control_conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO bank_connections (
                    connection_id, mandant_id, protocol, label, endpoint_url, bank_code,
                    user_id, partner_id, host_id, iban, secret_key_ref,
                    last_sync_at, last_sync_status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    record["mandant_id"],
                    record["protocol"],
                    record["label"],
                    record.get("endpoint_url", ""),
                    record.get("bank_code", ""),
                    record.get("user_id", ""),
                    record.get("partner_id", ""),
                    record.get("host_id", ""),
                    record.get("iban", ""),
                    record["secret_key_ref"],
                    record.get("last_sync_at"),
                    record.get("last_sync_status"),
                    record.get("created_at", now),
                ),
            )
        return self.get_bank_connection(cid) or {}

    def list_bank_connections(self, mandant_id: str) -> list[dict[str, Any]]:
        with self._control_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM bank_connections WHERE mandant_id = ? ORDER BY created_at DESC",
                (mandant_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_bank_connection(self, connection_id: str) -> dict[str, Any] | None:
        with self._control_conn() as conn:
            row = conn.execute(
                "SELECT * FROM bank_connections WHERE connection_id = ?",
                (connection_id,),
            ).fetchone()
        return dict(row) if row else None

    def update_bank_connection_sync(self, connection_id: str, status: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._control_conn() as conn:
            conn.execute(
                "UPDATE bank_connections SET last_sync_at = ?, last_sync_status = ? WHERE connection_id = ?",
                (now, status, connection_id),
            )

    # ------------------------------------------------------------------
    # GoBD Vault Objects
    # ------------------------------------------------------------------

    def insert_vault_object(self, mandant_id: str, obj: VaultObject) -> None:
        with self.mandant_conn(mandant_id) as conn:
            conn.execute(
                """
                INSERT INTO gobd_vault_objects (
                    object_id, raw_sha256, source_channel, original_filename, mime_type,
                    byte_size, encrypted_path, nonce_b64, dek_version, ingested_by, ingested_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    obj.object_id,
                    obj.raw_sha256,
                    obj.source_channel,
                    obj.original_filename,
                    obj.mime_type,
                    obj.byte_size,
                    obj.encrypted_path,
                    obj.nonce_b64,
                    obj.dek_version,
                    obj.ingested_by,
                    obj.ingested_at,
                ),
            )

    def get_vault_object(self, mandant_id: str, object_id: str) -> VaultObject | None:
        with self.mandant_conn(mandant_id) as conn:
            row = conn.execute(
                "SELECT * FROM gobd_vault_objects WHERE object_id = ?",
                (object_id,),
            ).fetchone()
        return VaultObject(**dict(row)) if row else None

    def get_vault_object_by_sha256(self, mandant_id: str, raw_sha256: str) -> VaultObject | None:
        with self.mandant_conn(mandant_id) as conn:
            row = conn.execute(
                "SELECT * FROM gobd_vault_objects WHERE raw_sha256 = ?",
                (raw_sha256,),
            ).fetchone()
        return VaultObject(**dict(row)) if row else None

    # ------------------------------------------------------------------
    # Hash-Chained Append-Only Audit Events
    # ------------------------------------------------------------------

    def append_audit_event(
        self,
        *,
        mandant_id: str,
        actor: str,
        actor_role: str,
        action: str,
        entity_type: str,
        entity_id: str,
        payload: dict[str, Any] | None = None,
    ) -> AuditEvent:
        event_id = f"aud_{uuid.uuid4().hex[:16]}"
        occurred_at = datetime.now(timezone.utc).isoformat()
        payload_dict = payload or {}
        payload_json = _canonical_json(payload_dict)

        with self.mandant_conn(mandant_id) as conn:
            last = conn.execute(
                "SELECT event_hash FROM audit_events ORDER BY seq_no DESC LIMIT 1"
            ).fetchone()
            prev_hash = str(last["event_hash"]) if last else GENESIS_HASH
            event_hash = _compute_audit_hash(
                prev_hash, event_id, occurred_at, actor, actor_role, action, entity_type, entity_id, payload_json
            )
            cur = conn.execute(
                """
                INSERT INTO audit_events (
                    event_id, occurred_at, actor, actor_role, action,
                    entity_type, entity_id, payload_json, prev_hash, event_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    occurred_at,
                    actor,
                    actor_role,
                    action,
                    entity_type,
                    entity_id,
                    payload_json,
                    prev_hash,
                    event_hash,
                ),
            )
            seq_no = int(cur.lastrowid or 0)

        return AuditEvent(
            seq_no=seq_no,
            event_id=event_id,
            occurred_at=occurred_at,
            actor=actor,
            actor_role=actor_role,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            payload=payload_dict,
            prev_hash=prev_hash,
            event_hash=event_hash,
        )

    def list_audit_events(self, mandant_id: str, limit: int = 200) -> list[AuditEvent]:
        with self.mandant_conn(mandant_id) as conn:
            rows = conn.execute(
                "SELECT * FROM audit_events ORDER BY seq_no DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            AuditEvent(
                seq_no=int(r["seq_no"]),
                event_id=r["event_id"],
                occurred_at=r["occurred_at"],
                actor=r["actor"],
                actor_role=r["actor_role"],
                action=r["action"],
                entity_type=r["entity_type"],
                entity_id=r["entity_id"],
                payload=json.loads(r["payload_json"] or "{}"),
                prev_hash=r["prev_hash"],
                event_hash=r["event_hash"],
            )
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Documents
    # ------------------------------------------------------------------

    def insert_document(self, mandant_id: str, doc: DocumentRecord) -> DocumentRecord:
        now = doc.created_at or datetime.now(timezone.utc).isoformat()
        with self.mandant_conn(mandant_id) as conn:
            conn.execute(
                """
                INSERT INTO documents (
                    doc_id, vault_object_id, raw_sha256, source_channel, original_filename,
                    doc_format, ocr_skipped, en16931_valid, br_de_valid, pdf_xml_mismatch,
                    pdf_visible_gross_cents, xml_gross_cents, validation_issues_json,
                    extracted_fields_json, field_confidences_json, overall_confidence,
                    extracted_xml_vault_id, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    doc.doc_id,
                    doc.vault_object_id,
                    doc.raw_sha256,
                    doc.source_channel,
                    doc.original_filename,
                    doc.doc_format,
                    int(doc.ocr_skipped),
                    None if doc.en16931_valid is None else int(doc.en16931_valid),
                    None if doc.br_de_valid is None else int(doc.br_de_valid),
                    int(doc.pdf_xml_mismatch),
                    doc.pdf_visible_gross_cents,
                    doc.xml_gross_cents,
                    json.dumps([i.model_dump() for i in doc.validation_issues], ensure_ascii=False),
                    json.dumps(doc.extracted_fields, ensure_ascii=False),
                    json.dumps(doc.field_confidences, ensure_ascii=False),
                    doc.overall_confidence,
                    doc.extracted_xml_vault_id,
                    doc.status,
                    now,
                ),
            )
        return doc.model_copy(update={"created_at": now})

    def get_document(self, mandant_id: str, doc_id: str) -> DocumentRecord | None:
        with self.mandant_conn(mandant_id) as conn:
            row = conn.execute("SELECT * FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
        return self._row_to_document(row) if row else None

    def list_documents(self, mandant_id: str, limit: int = 200) -> list[DocumentRecord]:
        with self.mandant_conn(mandant_id) as conn:
            rows = conn.execute(
                "SELECT * FROM documents ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._row_to_document(r) for r in rows]

    @staticmethod
    def _row_to_document(row: sqlite3.Row) -> DocumentRecord:
        issues_raw = json.loads(row["validation_issues_json"] or "[]")
        return DocumentRecord(
            doc_id=row["doc_id"],
            vault_object_id=row["vault_object_id"],
            raw_sha256=row["raw_sha256"],
            source_channel=row["source_channel"],
            original_filename=row["original_filename"],
            doc_format=row["doc_format"],
            ocr_skipped=bool(row["ocr_skipped"]),
            en16931_valid=None if row["en16931_valid"] is None else bool(row["en16931_valid"]),
            br_de_valid=None if row["br_de_valid"] is None else bool(row["br_de_valid"]),
            pdf_xml_mismatch=bool(row["pdf_xml_mismatch"]),
            pdf_visible_gross_cents=row["pdf_visible_gross_cents"],
            xml_gross_cents=row["xml_gross_cents"],
            validation_issues=[ValidationIssue(**i) for i in issues_raw],
            extracted_fields=json.loads(row["extracted_fields_json"] or "{}"),
            field_confidences=json.loads(row["field_confidences_json"] or "{}"),
            overall_confidence=float(row["overall_confidence"] or 0.0),
            extracted_xml_vault_id=row["extracted_xml_vault_id"],
            status=row["status"],
            created_at=row["created_at"],
        )

    # ------------------------------------------------------------------
    # Bank Statements & Transactions
    # ------------------------------------------------------------------

    def insert_bank_statement(self, mandant_id: str, stmt: CanonicalBankStatement) -> CanonicalBankStatement:
        now = stmt.created_at or datetime.now(timezone.utc).isoformat()
        with self.mandant_conn(mandant_id) as conn:
            conn.execute(
                """
                INSERT INTO bank_statements (
                    statement_id, vault_object_id, raw_sha256, source_format, message_type,
                    account_iban, statement_ref, currency, opening_balance_cents,
                    closing_balance_cents, statement_date, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    stmt.statement_id,
                    stmt.vault_object_id,
                    stmt.raw_sha256,
                    stmt.source_format,
                    stmt.message_type,
                    stmt.account_iban,
                    stmt.statement_ref,
                    stmt.currency,
                    stmt.opening_balance_cents,
                    stmt.closing_balance_cents,
                    stmt.statement_date,
                    now,
                ),
            )
            for tx in stmt.transactions:
                conn.execute(
                    """
                    INSERT INTO bank_transactions (
                        tx_id, statement_id, booking_date, value_date, amount_cents, currency,
                        credit_debit, bank_tx_code, return_reason_code, return_additional_info,
                        counterparty_name, counterparty_iban, remittance_unstructured,
                        remittance_structured_ref, mcc, matched_document_id, matched_entry_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tx.tx_id,
                        stmt.statement_id,
                        tx.booking_date,
                        tx.value_date,
                        tx.amount_cents,
                        tx.currency,
                        tx.credit_debit,
                        tx.bank_tx_code,
                        tx.return_reason_code,
                        tx.return_additional_info,
                        tx.counterparty_name,
                        tx.counterparty_iban,
                        tx.remittance_unstructured,
                        tx.remittance_structured_ref,
                        tx.mcc,
                        tx.matched_document_id,
                        tx.matched_entry_id,
                        now,
                    ),
                )
        return stmt.model_copy(update={"created_at": now})

    def list_bank_statements(self, mandant_id: str) -> list[CanonicalBankStatement]:
        with self.mandant_conn(mandant_id) as conn:
            s_rows = conn.execute("SELECT * FROM bank_statements ORDER BY created_at DESC").fetchall()
            out: list[CanonicalBankStatement] = []
            for s in s_rows:
                tx_rows = conn.execute(
                    "SELECT * FROM bank_transactions WHERE statement_id = ? ORDER BY booking_date DESC, tx_id ASC",
                    (s["statement_id"],),
                ).fetchall()
                out.append(
                    CanonicalBankStatement(
                        **dict(s),
                        transactions=[CanonicalBankTransaction(**dict(t)) for t in tx_rows],
                    )
                )
            return out

    def list_bank_transactions(self, mandant_id: str, limit: int = 500) -> list[CanonicalBankTransaction]:
        with self.mandant_conn(mandant_id) as conn:
            rows = conn.execute(
                "SELECT * FROM bank_transactions ORDER BY booking_date DESC, created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [CanonicalBankTransaction(**dict(r)) for r in rows]

    def get_bank_transaction(self, mandant_id: str, tx_id: str) -> CanonicalBankTransaction | None:
        with self.mandant_conn(mandant_id) as conn:
            row = conn.execute("SELECT * FROM bank_transactions WHERE tx_id = ?", (tx_id,)).fetchone()
        return CanonicalBankTransaction(**dict(row)) if row else None

    def link_transaction_document(self, mandant_id: str, tx_id: str, doc_id: str) -> None:
        with self.mandant_conn(mandant_id) as conn:
            conn.execute(
                "UPDATE bank_transactions SET matched_document_id = ? WHERE tx_id = ?",
                (doc_id, tx_id),
            )

    # ------------------------------------------------------------------
    # Versioned Pre-Booking Rules
    # ------------------------------------------------------------------

    def list_rules(self, mandant_id: str, *, active_only: bool = True) -> list[PrebookingRule]:
        sql = "SELECT * FROM prebooking_rules"
        if active_only:
            sql += " WHERE is_active = 1"
        sql += " ORDER BY priority ASC, version DESC, created_at DESC"
        with self.mandant_conn(mandant_id) as conn:
            rows = conn.execute(sql).fetchall()
        return [self._row_to_rule(r) for r in rows]

    def insert_rule(self, mandant_id: str, rule: PrebookingRule) -> PrebookingRule:
        now = rule.created_at or datetime.now(timezone.utc).isoformat()
        with self.mandant_conn(mandant_id) as conn:
            conn.execute(
                """
                INSERT INTO prebooking_rules (
                    rule_id, rule_family_id, version, is_active, priority,
                    match_iban, match_vendor, match_vat_id, match_mcc, match_pattern,
                    match_return_code, debit_account, credit_account, datev_tax_key,
                    booking_text_template, created_by, source, superseded_by_rule_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rule.rule_id,
                    rule.rule_family_id,
                    rule.version,
                    int(rule.is_active),
                    rule.priority,
                    rule.match_iban,
                    rule.match_vendor,
                    rule.match_vat_id,
                    rule.match_mcc,
                    rule.match_pattern,
                    rule.match_return_code,
                    rule.debit_account,
                    rule.credit_account,
                    rule.datev_tax_key,
                    rule.booking_text_template,
                    rule.created_by,
                    rule.source,
                    rule.superseded_by_rule_id,
                    now,
                ),
            )
        return rule.model_copy(update={"created_at": now})

    def supersede_rule(self, mandant_id: str, old_rule_id: str, new_rule_id: str) -> None:
        with self.mandant_conn(mandant_id) as conn:
            conn.execute(
                "UPDATE prebooking_rules SET is_active = 0, superseded_by_rule_id = ? WHERE rule_id = ?",
                (new_rule_id, old_rule_id),
            )

    @staticmethod
    def _row_to_rule(row: sqlite3.Row) -> PrebookingRule:
        d = dict(row)
        d["is_active"] = bool(d["is_active"])
        return PrebookingRule(**d)

    # ------------------------------------------------------------------
    # Posting Batches (Buchungsstapel) & Festschreibung
    # ------------------------------------------------------------------

    def get_or_create_open_batch(self, mandant_id: str, entry_date_iso: str) -> PostingBatch:
        d = date.fromisoformat(entry_date_iso[:10])
        year, month = d.year, d.month
        with self.mandant_conn(mandant_id) as conn:
            row = conn.execute(
                """
                SELECT * FROM posting_batches
                WHERE period_year = ? AND period_month = ? AND status = 'open'
                ORDER BY created_at DESC LIMIT 1
                """,
                (year, month),
            ).fetchone()
            if row:
                return PostingBatch(**dict(row))

            last_day = calendar.monthrange(year, month)[1]
            p_start = date(year, month, 1).isoformat()
            p_end = date(year, month, last_day).isoformat()
            deadline = compute_ustva_deadline(year, month).isoformat()
            batch_id = f"batch_{year}{month:02d}_{uuid.uuid4().hex[:6]}"
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                """
                INSERT INTO posting_batches (
                    batch_id, period_year, period_month, period_start, period_end,
                    ustva_deadline, description, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?)
                """,
                (batch_id, year, month, p_start, p_end, deadline, f"Buchungsstapel {year}-{month:02d}", now),
            )
            created = conn.execute("SELECT * FROM posting_batches WHERE batch_id = ?", (batch_id,)).fetchone()
            return PostingBatch(**dict(created))

    def get_batch(self, mandant_id: str, batch_id: str) -> PostingBatch | None:
        with self.mandant_conn(mandant_id) as conn:
            row = conn.execute("SELECT * FROM posting_batches WHERE batch_id = ?", (batch_id,)).fetchone()
        return PostingBatch(**dict(row)) if row else None

    def list_batches(self, mandant_id: str) -> list[PostingBatch]:
        with self.mandant_conn(mandant_id) as conn:
            rows = conn.execute(
                "SELECT * FROM posting_batches ORDER BY period_year DESC, period_month DESC, created_at DESC"
            ).fetchall()
        return [PostingBatch(**dict(r)) for r in rows]

    # ------------------------------------------------------------------
    # Journal Entries & Lines
    # ------------------------------------------------------------------

    def insert_journal_entry(self, mandant_id: str, entry: JournalEntry) -> JournalEntry:
        now = entry.created_at or datetime.now(timezone.utc).isoformat()
        with self.mandant_conn(mandant_id) as conn:
            conn.execute(
                """
                INSERT INTO journal_entries (
                    entry_id, posting_batch_id, posting_number, entry_date, document_id,
                    document_sha256, bank_tx_id, booking_text, currency, gross_amount_cents,
                    net_amount_cents, vat_amount_cents, vat_rate, datev_tax_key, debit_account,
                    credit_account, status, proposal_source, rule_id, confidence,
                    requires_mismatch_review, is_locked, is_reversal, reverses_entry_id,
                    reversal_reason, proposed_by, approved_by, approved_by_role, approved_at,
                    locked_at, prev_entry_hash, entry_hash, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry.entry_id,
                    entry.posting_batch_id,
                    entry.posting_number,
                    entry.entry_date,
                    entry.document_id,
                    entry.document_sha256,
                    entry.bank_tx_id,
                    entry.booking_text,
                    entry.currency,
                    entry.gross_amount_cents,
                    entry.net_amount_cents,
                    entry.vat_amount_cents,
                    entry.vat_rate,
                    entry.datev_tax_key,
                    entry.debit_account,
                    entry.credit_account,
                    entry.status,
                    entry.proposal_source,
                    entry.rule_id,
                    entry.confidence,
                    int(entry.requires_mismatch_review),
                    int(entry.is_locked),
                    int(entry.is_reversal),
                    entry.reverses_entry_id,
                    entry.reversal_reason,
                    entry.proposed_by,
                    entry.approved_by,
                    entry.approved_by_role,
                    entry.approved_at,
                    entry.locked_at,
                    entry.prev_entry_hash,
                    entry.entry_hash,
                    now,
                ),
            )
            lines = entry.lines
            if not lines:
                lines = [
                    JournalEntryLine(
                        line_id=f"ln_{uuid.uuid4().hex[:12]}",
                        entry_id=entry.entry_id,
                        line_no=1,
                        account=entry.debit_account,
                        side="S",
                        amount_cents=entry.gross_amount_cents,
                        datev_tax_key=entry.datev_tax_key,
                        description=entry.booking_text,
                    ),
                    JournalEntryLine(
                        line_id=f"ln_{uuid.uuid4().hex[:12]}",
                        entry_id=entry.entry_id,
                        line_no=2,
                        account=entry.credit_account,
                        side="H",
                        amount_cents=entry.gross_amount_cents,
                        datev_tax_key="0",
                        description=entry.booking_text,
                    ),
                ]
            for ln in lines:
                conn.execute(
                    """
                    INSERT INTO journal_entry_lines (
                        line_id, entry_id, line_no, account, side, amount_cents, datev_tax_key, description
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ln.line_id,
                        entry.entry_id,
                        ln.line_no,
                        ln.account,
                        ln.side,
                        ln.amount_cents,
                        ln.datev_tax_key,
                        ln.description,
                    ),
                )
        return self.get_journal_entry(mandant_id, entry.entry_id)  # type: ignore[return-value]

    def get_journal_entry(self, mandant_id: str, entry_id: str) -> JournalEntry | None:
        with self.mandant_conn(mandant_id) as conn:
            row = conn.execute("SELECT * FROM journal_entries WHERE entry_id = ?", (entry_id,)).fetchone()
            if not row:
                return None
            line_rows = conn.execute(
                "SELECT * FROM journal_entry_lines WHERE entry_id = ? ORDER BY line_no ASC",
                (entry_id,),
            ).fetchall()
        return self._row_to_entry(row, line_rows)

    def list_journal_entries(
        self,
        mandant_id: str,
        *,
        status: str | None = None,
        batch_id: str | None = None,
        limit: int = 500,
    ) -> list[JournalEntry]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if batch_id:
            clauses.append("posting_batch_id = ?")
            params.append(batch_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self.mandant_conn(mandant_id) as conn:
            rows = conn.execute(
                f"SELECT * FROM journal_entries {where} ORDER BY entry_date DESC, created_at DESC LIMIT ?",
                params,
            ).fetchall()
            out: list[JournalEntry] = []
            for r in rows:
                lrows = conn.execute(
                    "SELECT * FROM journal_entry_lines WHERE entry_id = ? ORDER BY line_no ASC",
                    (r["entry_id"],),
                ).fetchall()
                out.append(self._row_to_entry(r, lrows))
        return out

    def update_unlocked_entry(
        self,
        mandant_id: str,
        entry_id: str,
        updates: dict[str, Any],
    ) -> JournalEntry:
        allowed = {"debit_account", "credit_account", "datev_tax_key", "booking_text", "status", "approved_by", "approved_by_role", "approved_at", "requires_mismatch_review"}
        clean = {k: v for k, v in updates.items() if k in allowed}
        if not clean:
            entry = self.get_journal_entry(mandant_id, entry_id)
            if not entry:
                raise FileNotFoundError(f"Entry '{entry_id}' not found.")
            return entry
        sets = ", ".join(f"{k} = ?" for k in clean.keys())
        vals = list(clean.values()) + [entry_id]
        try:
            with self.mandant_conn(mandant_id) as conn:
                conn.execute(f"UPDATE journal_entries SET {sets} WHERE entry_id = ?", vals)
                if "debit_account" in clean or "credit_account" in clean or "datev_tax_key" in clean or "booking_text" in clean:
                    cur_row = conn.execute("SELECT * FROM journal_entries WHERE entry_id = ?", (entry_id,)).fetchone()
                    if cur_row:
                        conn.execute(
                            "UPDATE journal_entry_lines SET account = ?, datev_tax_key = ?, description = ? WHERE entry_id = ? AND line_no = 1",
                            (cur_row["debit_account"], cur_row["datev_tax_key"], cur_row["booking_text"], entry_id),
                        )
                        conn.execute(
                            "UPDATE journal_entry_lines SET account = ?, description = ? WHERE entry_id = ? AND line_no = 2",
                            (cur_row["credit_account"], cur_row["booking_text"], entry_id),
                        )
        except sqlite3.IntegrityError as exc:
            raise GoBDError(str(exc)) from exc
        return self.get_journal_entry(mandant_id, entry_id)  # type: ignore[return-value]

    def delete_unlocked_entry(self, mandant_id: str, entry_id: str) -> None:
        try:
            with self.mandant_conn(mandant_id) as conn:
                conn.execute("DELETE FROM journal_entry_lines WHERE entry_id = ?", (entry_id,))
                cur = conn.execute("DELETE FROM journal_entries WHERE entry_id = ?", (entry_id,))
                if cur.rowcount == 0:
                    raise FileNotFoundError(f"Entry '{entry_id}' not found.")
        except sqlite3.IntegrityError as exc:
            raise GoBDError(str(exc)) from exc

    def lock_posting_batch(
        self,
        *,
        mandant_id: str,
        batch_id: str,
        actor: str,
        actor_role: str,
    ) -> PostingBatch:
        """Execute GoBD Festschreibung: hash-chain approved entries and lock batch & entries permanently."""
        now = datetime.now(timezone.utc).isoformat()
        with self.mandant_conn(mandant_id) as conn:
            batch_row = conn.execute(
                "SELECT * FROM posting_batches WHERE batch_id = ?",
                (batch_id,),
            ).fetchone()
            if not batch_row:
                raise FileNotFoundError(f"Batch '{batch_id}' not found.")
            if batch_row["status"] == "locked":
                raise GoBDError(f"Batch '{batch_id}' is already locked (festgeschrieben).")

            entries = conn.execute(
                "SELECT * FROM journal_entries WHERE posting_batch_id = ? ORDER BY entry_date ASC, created_at ASC, entry_id ASC",
                (batch_id,),
            ).fetchall()
            if not entries:
                raise ValueError(f"Cannot lock empty posting batch '{batch_id}'.")

            unapproved = [e["entry_id"] for e in entries if e["status"] == "pending_approval"]
            if unapproved:
                raise GoBDError(
                    f"Cannot lock batch '{batch_id}': {len(unapproved)} pending_approval entries remain ({', '.join(unapproved[:5])})."
                )

            approved_entries = [e for e in entries if e["status"] == "approved"]
            if not approved_entries:
                raise ValueError(f"Cannot lock batch '{batch_id}': no approved entries to finalize.")

            last_locked = conn.execute(
                "SELECT posting_number, entry_hash FROM journal_entries WHERE is_locked = 1 ORDER BY posting_number DESC LIMIT 1"
            ).fetchone()
            next_no = (int(last_locked["posting_number"]) + 1) if last_locked and last_locked["posting_number"] else 1
            prev_hash = str(last_locked["entry_hash"]) if last_locked and last_locked["entry_hash"] else GENESIS_HASH

            entry_hashes: list[str] = []
            for e in approved_entries:
                lrows = conn.execute(
                    "SELECT * FROM journal_entry_lines WHERE entry_id = ? ORDER BY line_no ASC",
                    (e["entry_id"],),
                ).fetchall()
                e_dict = dict(e)
                e_dict["posting_number"] = next_no
                e_hash = _compute_entry_hash(prev_hash, e_dict, [dict(lr) for lr in lrows])
                conn.execute(
                    """
                    UPDATE journal_entries
                    SET posting_number = ?, status = 'locked', is_locked = 1,
                        locked_at = ?, prev_entry_hash = ?, entry_hash = ?
                    WHERE entry_id = ?
                    """,
                    (next_no, now, prev_hash, e_hash, e["entry_id"]),
                )
                entry_hashes.append(e_hash)
                prev_hash = e_hash
                next_no += 1

            last_batch = conn.execute(
                "SELECT batch_hash FROM posting_batches WHERE status = 'locked' ORDER BY locked_at DESC LIMIT 1"
            ).fetchone()
            prev_batch_hash = str(last_batch["batch_hash"]) if last_batch and last_batch["batch_hash"] else GENESIS_HASH
            batch_hash = hashlib.sha256(
                f"{prev_batch_hash}|{batch_id}|{'|'.join(entry_hashes)}".encode("utf-8")
            ).hexdigest()

            conn.execute(
                """
                UPDATE posting_batches
                SET status = 'locked', locked_by = ?, locked_by_role = ?, locked_at = ?,
                    prev_batch_hash = ?, batch_hash = ?
                WHERE batch_id = ?
                """,
                (actor, actor_role, now, prev_batch_hash, batch_hash, batch_id),
            )
            locked_batch = conn.execute(
                "SELECT * FROM posting_batches WHERE batch_id = ?",
                (batch_id,),
            ).fetchone()

        self.append_audit_event(
            mandant_id=mandant_id,
            actor=actor,
            actor_role=actor_role,
            action="BATCH_FESTSCHREIBUNG_LOCKED",
            entity_type="posting_batch",
            entity_id=batch_id,
            payload={
                "locked_entries_count": len(entry_hashes),
                "batch_hash": batch_hash,
                "prev_batch_hash": prev_batch_hash,
                "ustva_deadline": locked_batch["ustva_deadline"],
            },
        )
        return PostingBatch(**dict(locked_batch))

    def create_reversal_entry(
        self,
        *,
        mandant_id: str,
        original_entry_id: str,
        reason: str,
        actor: str,
        actor_role: str,
    ) -> JournalEntry:
        """Create a Generalumkehrbuchung (linked reversal entry) against an approved/locked booking."""
        clean_reason = (reason or "").strip()
        if len(clean_reason) < 3:
            raise ValueError("Reversal reason is mandatory (at least 3 characters).")
        orig = self.get_journal_entry(mandant_id, original_entry_id)
        if orig is None:
            raise FileNotFoundError(f"Original entry '{original_entry_id}' not found.")
        if orig.status not in {"approved", "locked"}:
            raise GoBDError(f"Only approved or locked entries can be reversed (current status: {orig.status}).")

        rev_id = f"rev_{uuid.uuid4().hex[:12]}"
        today = date.today().isoformat()
        batch = self.get_or_create_open_batch(mandant_id, today)
        now = datetime.now(timezone.utc).isoformat()

        inverted_lines = [
            JournalEntryLine(
                line_id=f"ln_{uuid.uuid4().hex[:12]}",
                entry_id=rev_id,
                line_no=ln.line_no,
                account=ln.account,
                side="H" if ln.side == "S" else "S",
                amount_cents=ln.amount_cents,
                datev_tax_key=ln.datev_tax_key,
                description=f"Storno: {ln.description}"[:120],
            )
            for ln in orig.lines
        ]

        rev_entry = JournalEntry(
            entry_id=rev_id,
            posting_batch_id=batch.batch_id,
            entry_date=today,
            document_id=orig.document_id,
            document_sha256=orig.document_sha256,
            bank_tx_id=orig.bank_tx_id,
            booking_text=f"STORNO {orig.posting_number or orig.entry_id}: {orig.booking_text}"[:120],
            currency=orig.currency,
            gross_amount_cents=orig.gross_amount_cents,
            net_amount_cents=orig.net_amount_cents,
            vat_amount_cents=orig.vat_amount_cents,
            vat_rate=orig.vat_rate,
            datev_tax_key=orig.datev_tax_key,
            debit_account=orig.credit_account,
            credit_account=orig.debit_account,
            status="approved",
            proposal_source="reversal",
            rule_id=orig.rule_id,
            confidence=1.0,
            requires_mismatch_review=False,
            is_locked=False,
            is_reversal=True,
            reverses_entry_id=orig.entry_id,
            reversal_reason=clean_reason,
            proposed_by=actor,
            approved_by=actor,
            approved_by_role=actor_role,
            approved_at=now,
            created_at=now,
            lines=inverted_lines,
        )
        saved = self.insert_journal_entry(mandant_id, rev_entry)
        self.append_audit_event(
            mandant_id=mandant_id,
            actor=actor,
            actor_role=actor_role,
            action="JOURNAL_ENTRY_REVERSED",
            entity_type="journal_entry",
            entity_id=saved.entry_id,
            payload={
                "reverses_entry_id": orig.entry_id,
                "reason": clean_reason,
                "gross_amount_cents": saved.gross_amount_cents,
                "document_sha256": saved.document_sha256,
            },
        )
        return saved

    def verify_gobd_chains(self, mandant_id: str) -> dict[str, Any]:
        """Verify SHA-256 hash chains for all audit events and all locked journal entries."""
        errors: list[str] = []
        with self.mandant_conn(mandant_id) as conn:
            aud_rows = conn.execute("SELECT * FROM audit_events ORDER BY seq_no ASC").fetchall()
            prev_aud = GENESIS_HASH
            for r in aud_rows:
                if r["prev_hash"] != prev_aud:
                    errors.append(f"Audit chain break at seq_no={r['seq_no']} ({r['event_id']}): prev_hash mismatch.")
                expected = _compute_audit_hash(
                    r["prev_hash"],
                    r["event_id"],
                    r["occurred_at"],
                    r["actor"],
                    r["actor_role"],
                    r["action"],
                    r["entity_type"],
                    r["entity_id"],
                    r["payload_json"],
                )
                if r["event_hash"] != expected:
                    errors.append(f"Audit hash tamper detected at seq_no={r['seq_no']} ({r['event_id']}).")
                prev_aud = r["event_hash"]

            entry_rows = conn.execute(
                "SELECT * FROM journal_entries WHERE is_locked = 1 ORDER BY posting_number ASC"
            ).fetchall()
            prev_ent = GENESIS_HASH
            for er in entry_rows:
                lrows = conn.execute(
                    "SELECT * FROM journal_entry_lines WHERE entry_id = ? ORDER BY line_no ASC",
                    (er["entry_id"],),
                ).fetchall()
                if er["prev_entry_hash"] != prev_ent:
                    errors.append(
                        f"Ledger chain break at posting_number={er['posting_number']} ({er['entry_id']}): prev_entry_hash mismatch."
                    )
                expected_e = _compute_entry_hash(er["prev_entry_hash"], dict(er), [dict(lr) for lr in lrows])
                if er["entry_hash"] != expected_e:
                    errors.append(
                        f"Ledger entry hash tamper detected at posting_number={er['posting_number']} ({er['entry_id']})."
                    )
                prev_ent = er["entry_hash"]

        return {
            "valid": len(errors) == 0,
            "audit_events_checked": len(aud_rows),
            "locked_entries_checked": len(entry_rows),
            "errors": errors,
        }

    @staticmethod
    def _row_to_entry(row: sqlite3.Row, line_rows: list[sqlite3.Row]) -> JournalEntry:
        d = dict(row)
        d["requires_mismatch_review"] = bool(d["requires_mismatch_review"])
        d["is_locked"] = bool(d["is_locked"])
        d["is_reversal"] = bool(d["is_reversal"])
        lines = [JournalEntryLine(**dict(lr)) for lr in line_rows]
        return JournalEntry(**d, lines=lines)
