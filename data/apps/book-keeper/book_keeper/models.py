"""Pydantic v2 domain models for Perfient Book Keeper."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

ChartOfAccounts = Literal["SKR03", "SKR04"]
AccountingMethod = Literal["Bilanz", "EUER"]
UstvaFrequency = Literal["monthly", "quarterly", "annual"]
EntryStatus = Literal["pending_approval", "approved", "rejected", "locked"]
BatchStatus = Literal["open", "locked"]
ProposalSource = Literal["mandant_rule", "mcc_rule", "local_llm", "manual", "mcp_draft", "reversal"]
AdvisorRole = Literal["steuerberater", "finanzbuchhalter", "pruefer_readonly", "mcp_agent"]
DocFormat = Literal["zugferd", "xrechnung_cii", "xrechnung_ubl", "pdf_ocr", "image_ocr"]


class GoBDError(Exception):
    """Raised on any GoBD immutability or hash-chain violation."""


class GoBDIntegrityError(GoBDError):
    """Raised when ciphertext, SHA-256 hash, or DEK isolation check fails."""


class StBerGPolicyError(PermissionError):
    """Raised when an unauthorized actor (e.g., MCP agent) attempts sign-off or locking."""


class VaultLockedError(RuntimeError):
    """Raised when an encrypted vault operation is attempted while the KEK is locked."""


class OfflinePolicyError(PermissionError):
    """Raised if code attempts to call a non-local / cloud inference endpoint."""


class MandantCreate(BaseModel):
    slug: str = Field(min_length=2, max_length=40, pattern=r"^[a-z0-9][a-z0-9_-]{1,39}$")
    name: str = Field(min_length=1, max_length=128)
    beraternummer: str = Field(default="12345", min_length=4, max_length=7)
    mandantennummer: str = Field(min_length=1, max_length=5)
    chart_of_accounts: ChartOfAccounts = "SKR03"
    accounting_method: AccountingMethod = "Bilanz"
    fiscal_year_start_month: int = Field(default=1, ge=1, le=12)
    ustva_frequency: UstvaFrequency = "monthly"
    watch_folder: str | None = None
    watch_folders: list[str] = Field(default_factory=list)
    imap_account_id: str | None = None
    imap_folder: str = "INBOX"


class MandantIngestionConfigUpdate(BaseModel):
    imap_account_id: str | None = None
    imap_folder: str = Field(default="INBOX", min_length=1, max_length=128)
    watch_folders: list[str] = Field(default_factory=list, max_length=32)


class Mandant(BaseModel):
    mandant_id: str
    slug: str
    schema_name: str
    db_role: str
    name: str
    beraternummer: str
    mandantennummer: str
    chart_of_accounts: ChartOfAccounts
    accounting_method: AccountingMethod
    fiscal_year_start_month: int = 1
    ustva_frequency: UstvaFrequency = "monthly"
    watch_folder: str | None = None
    watch_folders: list[str] = Field(default_factory=list)
    imap_account_id: str | None = None
    imap_folder: str = "INBOX"
    dek_version: int = 1
    active: bool = True
    created_at: str = ""


class VaultObject(BaseModel):
    object_id: str
    raw_sha256: str
    source_channel: str
    original_filename: str
    mime_type: str
    byte_size: int
    encrypted_path: str
    nonce_b64: str
    dek_version: int
    ingested_by: str
    ingested_at: str
    deduplicated: bool = False


class ValidationIssue(BaseModel):
    code: str
    severity: Literal["error", "warning", "info"]
    message: str
    rule: str = ""


class DocumentRecord(BaseModel):
    doc_id: str
    vault_object_id: str
    raw_sha256: str
    source_channel: str
    original_filename: str
    doc_format: DocFormat
    ocr_skipped: bool = False
    en16931_valid: bool | None = None
    br_de_valid: bool | None = None
    pdf_xml_mismatch: bool = False
    pdf_visible_gross_cents: int | None = None
    xml_gross_cents: int | None = None
    validation_issues: list[ValidationIssue] = Field(default_factory=list)
    extracted_fields: dict[str, Any] = Field(default_factory=dict)
    field_confidences: dict[str, float] = Field(default_factory=dict)
    overall_confidence: float = 0.0
    extracted_xml_vault_id: str | None = None
    status: str = "ingested"
    created_at: str = ""


class CanonicalBankTransaction(BaseModel):
    tx_id: str
    statement_id: str
    booking_date: str
    value_date: str
    amount_cents: int
    currency: str = "EUR"
    credit_debit: Literal["CRDT", "DBIT"]
    bank_tx_code: str | None = None
    return_reason_code: str | None = None
    return_additional_info: str | None = None
    counterparty_name: str = ""
    counterparty_iban: str = ""
    remittance_unstructured: str = ""
    remittance_structured_ref: str = ""
    mcc: str | None = None
    matched_document_id: str | None = None
    matched_entry_id: str | None = None


class CanonicalBankStatement(BaseModel):
    statement_id: str
    vault_object_id: str
    raw_sha256: str
    source_format: str
    message_type: str
    account_iban: str
    statement_ref: str = ""
    currency: str = "EUR"
    opening_balance_cents: int = 0
    closing_balance_cents: int = 0
    statement_date: str | None = None
    transactions: list[CanonicalBankTransaction] = Field(default_factory=list)
    created_at: str = ""


class PrebookingRule(BaseModel):
    rule_id: str
    rule_family_id: str
    version: int = 1
    is_active: bool = True
    priority: int = 100
    match_iban: str | None = None
    match_vendor: str | None = None
    match_vat_id: str | None = None
    match_mcc: str | None = None
    match_pattern: str | None = None
    match_return_code: str | None = None
    debit_account: str
    credit_account: str
    datev_tax_key: str = "0"
    booking_text_template: str = ""
    created_by: str = "system"
    source: Literal["manual", "advisor_override", "seeded_mcc"] = "manual"
    superseded_by_rule_id: str | None = None
    created_at: str = ""


class PrebookingRuleCreate(BaseModel):
    priority: int = Field(default=100, ge=1, le=9999)
    match_iban: str | None = None
    match_vendor: str | None = None
    match_vat_id: str | None = None
    match_mcc: str | None = None
    match_pattern: str | None = None
    match_return_code: str | None = None
    debit_account: str = Field(min_length=3, max_length=8)
    credit_account: str = Field(min_length=3, max_length=8)
    datev_tax_key: str = "0"
    booking_text_template: str = ""


class JournalEntryLine(BaseModel):
    line_id: str
    entry_id: str
    line_no: int
    account: str
    side: Literal["S", "H"]
    amount_cents: int
    datev_tax_key: str = "0"
    description: str = ""


class JournalEntry(BaseModel):
    entry_id: str
    posting_batch_id: str
    posting_number: int | None = None
    entry_date: str
    document_id: str | None = None
    document_sha256: str | None = None
    bank_tx_id: str | None = None
    booking_text: str
    currency: str = "EUR"
    gross_amount_cents: int
    net_amount_cents: int
    vat_amount_cents: int
    vat_rate: float = 0.0
    datev_tax_key: str = "0"
    debit_account: str
    credit_account: str
    status: EntryStatus = "pending_approval"
    proposal_source: ProposalSource = "manual"
    rule_id: str | None = None
    confidence: float = 0.0
    requires_mismatch_review: bool = False
    is_locked: bool = False
    is_reversal: bool = False
    reverses_entry_id: str | None = None
    reversal_reason: str | None = None
    proposed_by: str = "system"
    approved_by: str | None = None
    approved_by_role: str | None = None
    approved_at: str | None = None
    locked_at: str | None = None
    prev_entry_hash: str | None = None
    entry_hash: str | None = None
    created_at: str = ""
    lines: list[JournalEntryLine] = Field(default_factory=list)


class DraftEntryCreate(BaseModel):
    entry_date: str
    booking_text: str = Field(min_length=1, max_length=120)
    gross_amount_cents: int = Field(gt=0)
    net_amount_cents: int | None = None
    vat_amount_cents: int | None = None
    vat_rate: float = 0.0
    datev_tax_key: str = "0"
    debit_account: str = Field(min_length=3, max_length=8)
    credit_account: str = Field(min_length=3, max_length=8)
    currency: str = "EUR"
    document_id: str | None = None
    bank_tx_id: str | None = None


class ApprovalDecision(BaseModel):
    debit_account: str | None = None
    credit_account: str | None = None
    datev_tax_key: str | None = None
    booking_text: str | None = None
    acknowledge_mismatch: bool = False
    save_override_rule: bool = True
    actor_role: AdvisorRole = "steuerberater"


class ReversalRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=256)
    actor_role: AdvisorRole = "steuerberater"


class PostingBatch(BaseModel):
    batch_id: str
    period_year: int
    period_month: int
    period_start: str
    period_end: str
    ustva_deadline: str
    description: str = ""
    status: BatchStatus = "open"
    locked_by: str | None = None
    locked_by_role: str | None = None
    locked_at: str | None = None
    batch_hash: str | None = None
    prev_batch_hash: str | None = None
    created_at: str = ""


class AuditEvent(BaseModel):
    seq_no: int
    event_id: str
    occurred_at: str
    actor: str
    actor_role: str
    action: str
    entity_type: str
    entity_id: str
    payload: dict[str, Any] = Field(default_factory=dict)
    prev_hash: str
    event_hash: str
