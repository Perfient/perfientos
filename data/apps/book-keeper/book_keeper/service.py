"""High-level orchestration service for Perfient Book Keeper."""
from __future__ import annotations

import mimetypes
import os
import re
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path, PurePosixPath
from typing import Any

from book_keeper.bank_feed import BankStatementNormalizer, EBICSAdapter, FinTSAdapter
from book_keeper.chart_of_accounts import ChartOfAccountsRegistry
from book_keeper.crypto import MasterKeyManager, compute_sha256
from book_keeper.datev_export import DatevExtfExporter
from book_keeper.doc_pipeline import (
    EInvoiceProcessor,
    LocalOcrLlmExtractor,
    collect_watch_folder_files,
    extract_email_invoice_attachments,
    extract_embedded_xml_from_pdf,
    new_doc_id,
)
from book_keeper.elster_ustva import ElsterUstvaBuilder
from book_keeper.ledger_store import LedgerStore
from book_keeper.mcp_server import BookKeeperMcpServer
from book_keeper.models import (
    ApprovalDecision,
    CanonicalBankStatement,
    DocumentRecord,
    DraftEntryCreate,
    GoBDError,
    JournalEntry,
    Mandant,
    MandantCreate,
    MandantIngestionConfigUpdate,
    PostingBatch,
    PrebookingRule,
    PrebookingRuleCreate,
    ReversalRequest,
    StBerGPolicyError,
    ValidationIssue,
)
from book_keeper.prebooking import PrebookingEngine
from book_keeper.vault import GoBDVault

_HUMAN_APPROVER_ROLES = {"steuerberater", "finanzbuchhalter"}


class BookKeeperService:
    """Facade wiring vault encryption, per-Mandant ledgers, ingestion, pre-booking, DATEV, and MCP."""

    def __init__(
        self,
        *,
        base_dir: Path,
        vault_root: Path | None = None,
        watch_root: Path | None = None,
        export_root: Path | None = None,
        fints_adapter: FinTSAdapter | None = None,
        ebics_adapter: EBICSAdapter | None = None,
        prebooking_engine: PrebookingEngine | None = None,
    ):
        self.base_dir = Path(base_dir)
        self.vault_root = Path(vault_root or (self.base_dir / "vault"))
        self.watch_root = Path(watch_root or (self.base_dir / "watch"))
        self.export_root = Path(export_root or (self.base_dir / "exports"))
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.vault_root.mkdir(parents=True, exist_ok=True)
        self.watch_root.mkdir(parents=True, exist_ok=True)
        self.export_root.mkdir(parents=True, exist_ok=True)

        self.key_manager = MasterKeyManager(self.vault_root)
        self.vault = GoBDVault(self.vault_root)
        self.ledger = LedgerStore(self.base_dir)
        self.coa = ChartOfAccountsRegistry()
        self.bank_normalizer = BankStatementNormalizer()
        self.fints = fints_adapter or FinTSAdapter()
        self.ebics = ebics_adapter or EBICSAdapter()
        self.einvoice = EInvoiceProcessor()
        self.ocr_llm = LocalOcrLlmExtractor()
        self.prebooking = prebooking_engine or PrebookingEngine(self.coa)
        self.datev = DatevExtfExporter(self.coa)
        self.ustva = ElsterUstvaBuilder()
        self.mcp = BookKeeperMcpServer(self)

    # ------------------------------------------------------------------
    # Mandanten & DEK Isolation
    # ------------------------------------------------------------------

    def create_mandant(self, payload: MandantCreate, actor: str = "admin") -> Mandant:
        norm_slug = payload.slug.strip().lower().replace("-", "_")
        mid = f"m_{norm_slug}_{os.urandom(3).hex()}"
        _dek, wrapped_b64, nonce_b64 = self.key_manager.generate_mandant_dek(mid, version=1)
        default_watch = str(self.watch_root / norm_slug)
        watch_folders = [f.strip() for f in (payload.watch_folders or []) if f and f.strip()]
        if not watch_folders:
            watch_folders = [payload.watch_folder.strip()] if payload.watch_folder and payload.watch_folder.strip() else [default_watch]
        primary_watch = watch_folders[0]
        if primary_watch == default_watch:
            Path(default_watch).mkdir(parents=True, exist_ok=True)
        mandant = self.ledger.create_mandant(
            mandant_id=mid,
            slug=norm_slug,
            name=payload.name,
            beraternummer=payload.beraternummer,
            mandantennummer=payload.mandantennummer,
            chart_of_accounts=payload.chart_of_accounts,
            accounting_method=payload.accounting_method,
            fiscal_year_start_month=payload.fiscal_year_start_month,
            ustva_frequency=payload.ustva_frequency,
            watch_folder=primary_watch,
            watch_folders=watch_folders,
            imap_account_id=payload.imap_account_id,
            imap_folder=payload.imap_folder or "INBOX",
            wrapped_dek_b64=wrapped_b64,
            dek_nonce_b64=nonce_b64,
            dek_version=1,
        )
        self.ledger.append_audit_event(
            mandant_id=mandant.mandant_id,
            actor=actor,
            actor_role="steuerberater",
            action="MANDANT_CREATED",
            entity_type="mandant",
            entity_id=mandant.mandant_id,
            payload={
                "slug": mandant.slug,
                "schema_name": mandant.schema_name,
                "chart_of_accounts": mandant.chart_of_accounts,
                "beraternummer": mandant.beraternummer,
                "mandantennummer": mandant.mandantennummer,
                "watch_folders": watch_folders,
                "imap_account_id": mandant.imap_account_id,
            },
        )
        return mandant

    def _resolve_watch_folder_path(self, folder_spec: str) -> tuple[Path, bool]:
        """Resolve a watch folder spec safely. Returns (fs_path, can_move_after_ingest)."""
        spec = (folder_spec or "").strip()
        if not spec or "\x00" in spec:
            raise ValueError("Invalid watch folder path.")
        norm_spec = spec.replace("\\", "/")
        if ".." in PurePosixPath(norm_spec).parts:
            raise ValueError(f"Path traversal is forbidden in watch folder '{spec}'.")

        watch_root_res = self.watch_root.resolve()
        # Allow direct paths inside Book Keeper's own watch_root
        try:
            cand = Path(spec)
            if cand.is_absolute():
                resolved_cand = cand.resolve()
                if resolved_cand == watch_root_res or resolved_cand.is_relative_to(watch_root_res):
                    return resolved_cand, True
        except OSError:
            pass

        # Allow File Manager virtual paths via core.apps.files_policy (read-only safe)
        try:
            from core.apps.files_policy import resolve_file_manager_path

            fm_res = resolve_file_manager_path(norm_spec, require_write=False)
            if fm_res.is_virtual_root or fm_res.fs_path is None:
                raise ValueError(f"Watch folder '{spec}' must point to a specific folder, not the root list.")
            return fm_res.fs_path, False
        except ImportError as exc:
            raise ValueError(
                f"Watch folder '{spec}' is outside watch_root ({watch_root_res}) and File Manager policy is unavailable."
            ) from exc
        except Exception as exc:
            detail = getattr(exc, "detail", str(exc))
            raise ValueError(f"Invalid watch folder '{spec}': {detail}") from exc

    def update_mandant_ingestion_config(
        self,
        mandant_id: str,
        payload: MandantIngestionConfigUpdate,
        actor: str = "advisor",
    ) -> Mandant:
        self.require_mandant(mandant_id)
        deduped: list[str] = []
        seen: set[str] = set()
        for raw_f in payload.watch_folders:
            cleaned = str(raw_f or "").strip()
            if not cleaned or cleaned in seen:
                continue
            self._resolve_watch_folder_path(cleaned)
            seen.add(cleaned)
            deduped.append(cleaned)

        updated = self.ledger.update_mandant_ingestion_config(
            mandant_id,
            watch_folders=deduped,
            imap_account_id=payload.imap_account_id,
            imap_folder=payload.imap_folder or "INBOX",
        )
        self.ledger.append_audit_event(
            mandant_id=mandant_id,
            actor=actor,
            actor_role="steuerberater",
            action="MANDANT_INGESTION_CONFIG_UPDATED",
            entity_type="mandant",
            entity_id=mandant_id,
            payload={
                "imap_account_id": updated.imap_account_id,
                "imap_folder": updated.imap_folder,
                "watch_folders": updated.watch_folders,
            },
        )
        return updated

    def list_mandanten(self) -> list[Mandant]:
        return self.ledger.list_mandanten()

    def require_mandant(self, mandant_id: str) -> Mandant:
        m = self.ledger.get_mandant(mandant_id)
        if m is None:
            raise FileNotFoundError(f"Mandant '{mandant_id}' not found.")
        return m

    def get_mandant_dek(self, mandant_id: str) -> tuple[bytes, int]:
        wrapped, nonce, version = self.ledger.get_mandant_dek_envelope(mandant_id)
        dek = self.key_manager.unwrap_mandant_dek(mandant_id, wrapped, nonce, version=version)
        return dek, version

    def get_mandant_status(self, mandant_id: str) -> dict[str, Any]:
        m = self.require_mandant(mandant_id)
        docs = self.ledger.list_documents(mandant_id)
        queue = self.ledger.list_journal_entries(mandant_id, status="pending_approval")
        batches = self.ledger.list_batches(mandant_id)
        txs = self.ledger.list_bank_transactions(mandant_id)
        integrity = self.ledger.verify_gobd_chains(mandant_id)
        return {
            "mandant": m.model_dump(),
            "documents_count": len(docs),
            "mismatch_documents_count": sum(1 for d in docs if d.pdf_xml_mismatch),
            "bank_transactions_count": len(txs),
            "return_code_tx_count": sum(1 for t in txs if t.return_reason_code),
            "pending_approval_count": len(queue),
            "batches_open": sum(1 for b in batches if b.status == "open"),
            "batches_locked": sum(1 for b in batches if b.status == "locked"),
            "gobd_chain_valid": integrity["valid"],
            "vault_unlocked": self.key_manager.is_unlocked(),
        }

    # ------------------------------------------------------------------
    # Documents & E-Invoices (Raw-First Vaulting + Mustang/BR-DE + OCR/LLM)
    # ------------------------------------------------------------------

    def ingest_document(
        self,
        *,
        mandant_id: str,
        raw_bytes: bytes,
        filename: str,
        source_channel: str = "web_upload",
        mime_type: str | None = None,
        actor: str = "system",
        auto_prebook: bool = False,
    ) -> DocumentRecord:
        mandant = self.require_mandant(mandant_id)
        dek, dek_version = self.get_mandant_dek(mandant_id)
        safe_name = Path(filename).name or "document.pdf"
        guessed_mime = mime_type or mimetypes.guess_type(safe_name)[0] or "application/octet-stream"

        # 1. Raw-first immutable GoBD vaulting
        v_obj = self.vault.store_raw(
            ledger_store=self.ledger,
            mandant_id=mandant_id,
            dek=dek,
            dek_version=dek_version,
            raw_bytes=raw_bytes,
            source_channel=source_channel,
            filename=safe_name,
            mime_type=guessed_mime,
            actor=actor,
        )

        ext = Path(safe_name).suffix.lower()
        doc_id = new_doc_id()
        issues: list[ValidationIssue] = []
        extracted_fields: dict[str, Any] = {}
        field_confidences: dict[str, float] = {}
        ocr_skipped = False
        en16931_valid: bool | None = None
        br_de_valid: bool | None = None
        pdf_xml_mismatch = False
        pdf_visible_gross_cents: int | None = None
        xml_gross_cents: int | None = None
        extracted_xml_vault_id: str | None = None
        doc_format = "pdf_ocr"

        # 2. Check embedded ZUGFeRD/Factur-X XML or standalone XRechnung XML
        xml_bytes: bytes | None = None
        xml_name: str | None = None
        is_pdf = ext == ".pdf" or raw_bytes.startswith(b"%PDF")
        is_xml = ext == ".xml" or raw_bytes.lstrip().startswith((b"<?xml", b"<rsm:", b"<ubl:", b"<Invoice", b"<CreditNote"))

        if is_xml:
            xml_name = safe_name
            xml_bytes = raw_bytes
        elif is_pdf:
            mustang_res = self.einvoice.try_mustang_service(raw_bytes, safe_name)
            if mustang_res and mustang_res.get("extracted_xml_b64"):
                import base64
                xml_name = "mustang-extracted.xml"
                xml_bytes = base64.b64decode(mustang_res["extracted_xml_b64"])
            else:
                xml_name, xml_bytes = extract_embedded_xml_from_pdf(raw_bytes)

        if xml_bytes:
            try:
                parsed = self.einvoice.parse_and_validate_xml(xml_bytes)
                doc_format = "zugferd" if is_pdf else parsed["doc_format"]
                extracted_fields = parsed["extracted_fields"]
                field_confidences = parsed["field_confidences"]
                en16931_valid = parsed["en16931_valid"]
                br_de_valid = parsed["br_de_valid"]
                issues.extend(parsed["validation_issues"])
                xml_gross_cents = extracted_fields.get("gross_amount_cents")

                # Archive extracted XML separately in vault for hybrid PDFs
                if is_pdf:
                    xml_v = self.vault.store_raw(
                        ledger_store=self.ledger,
                        mandant_id=mandant_id,
                        dek=dek,
                        dek_version=dek_version,
                        raw_bytes=xml_bytes,
                        source_channel="embedded_xml_extract",
                        filename=xml_name or "embedded.xml",
                        mime_type="application/xml",
                        actor=actor,
                    )
                    extracted_xml_vault_id = xml_v.object_id

                    # Cross-check visible PDF gross total vs XML gross total
                    pdf_xml_mismatch, pdf_visible_gross_cents, mismatch_issue = self.einvoice.cross_check_pdf_and_xml(
                        pdf_bytes=raw_bytes,
                        xml_gross_cents=xml_gross_cents,
                    )
                    if mismatch_issue is not None:
                        issues.append(mismatch_issue)

                # Skip OCR when valid structured XML exists
                if en16931_valid:
                    ocr_skipped = True
            except Exception as exc:
                issues.append(
                    ValidationIssue(
                        code="XML_PARSE_ERROR",
                        severity="warning",
                        message=f"Embedded XML could not be validated, falling back to OCR: {exc}",
                        rule="EN16931",
                    )
                )

        # 3. Run local OCR + local LLM when no valid XML exists
        if not ocr_skipped:
            ocr_res = self.ocr_llm.extract(raw_bytes, safe_name)
            if not xml_bytes:
                doc_format = ocr_res["doc_format"]
                extracted_fields = ocr_res["extracted_fields"]
                field_confidences = ocr_res["field_confidences"]
            else:
                # Merge missing fields only
                for k, v in ocr_res["extracted_fields"].items():
                    if not extracted_fields.get(k) and v not in (None, ""):
                        extracted_fields[k] = v
                        field_confidences[k] = ocr_res["field_confidences"].get(k, 0.5)

        vals = [v for v in field_confidences.values() if v > 0]
        overall_conf = round(sum(vals) / len(vals), 3) if vals else 0.0
        if pdf_xml_mismatch:
            overall_conf = min(overall_conf, 0.35)

        status = "mismatch_flagged" if pdf_xml_mismatch else ("validated" if ocr_skipped else "ingested")
        doc = DocumentRecord(
            doc_id=doc_id,
            vault_object_id=v_obj.object_id,
            raw_sha256=v_obj.raw_sha256,
            source_channel=source_channel,
            original_filename=safe_name,
            doc_format=doc_format,  # type: ignore[arg-type]
            ocr_skipped=ocr_skipped,
            en16931_valid=en16931_valid,
            br_de_valid=br_de_valid,
            pdf_xml_mismatch=pdf_xml_mismatch,
            pdf_visible_gross_cents=pdf_visible_gross_cents,
            xml_gross_cents=xml_gross_cents,
            validation_issues=issues,
            extracted_fields=extracted_fields,
            field_confidences=field_confidences,
            overall_confidence=overall_conf,
            extracted_xml_vault_id=extracted_xml_vault_id,
            status=status,
        )
        saved = self.ledger.insert_document(mandant_id, doc)
        self.ledger.append_audit_event(
            mandant_id=mandant_id,
            actor=actor,
            actor_role="mcp_agent",
            action="DOCUMENT_PROCESSED",
            entity_type="document",
            entity_id=saved.doc_id,
            payload={
                "raw_sha256": saved.raw_sha256,
                "doc_format": saved.doc_format,
                "ocr_skipped": saved.ocr_skipped,
                "pdf_xml_mismatch": saved.pdf_xml_mismatch,
                "en16931_valid": saved.en16931_valid,
                "br_de_valid": saved.br_de_valid,
            },
        )
        if auto_prebook:
            self.prebook_document(mandant_id, saved.doc_id, proposed_by=actor)
        return saved

    def scan_watch_folder(self, mandant_id: str, actor: str = "watch-scanner") -> dict[str, Any]:
        mandant = self.require_mandant(mandant_id)
        folder_specs = list(mandant.watch_folders) if mandant.watch_folders else [
            mandant.watch_folder or str(self.watch_root / mandant.slug)
        ]
        ingested: list[dict[str, Any]] = []
        skipped_duplicates = 0
        errors: list[dict[str, str]] = []
        folders_scanned: list[str] = []

        for spec in folder_specs:
            try:
                folder, can_move = self._resolve_watch_folder_path(spec)
            except Exception as exc:
                errors.append({"folder": spec, "error": str(exc)})
                continue
            folders_scanned.append(spec)
            files = collect_watch_folder_files(folder)
            for fpath in files:
                try:
                    raw = fpath.read_bytes()
                    raw_sha = compute_sha256(raw)
                    if not can_move and self.ledger.get_vault_object_by_sha256(mandant_id, raw_sha) is not None:
                        skipped_duplicates += 1
                        continue
                    doc = self.ingest_document(
                        mandant_id=mandant_id,
                        raw_bytes=raw,
                        filename=fpath.name,
                        source_channel="watch_folder",
                        actor=actor,
                        auto_prebook=True,
                    )
                    ingested.append(doc.model_dump())
                    if can_move:
                        done = folder / ".ingested"
                        done.mkdir(exist_ok=True)
                        fpath.rename(done / fpath.name)
                except Exception as exc:
                    errors.append({"folder": spec, "file": fpath.name, "error": str(exc)})

        return {
            "folder": folders_scanned[0] if folders_scanned else "",
            "folders_scanned": folders_scanned,
            "ingested": ingested,
            "skipped_duplicates": skipped_duplicates,
            "errors": errors,
        }

    def ingest_raw_eml(
        self,
        *,
        mandant_id: str,
        raw_eml_bytes: bytes,
        filename: str = "inbound.eml",
        actor: str = "imap-collector",
    ) -> list[DocumentRecord]:
        mandant = self.require_mandant(mandant_id)
        dek, dek_version = self.get_mandant_dek(mandant_id)
        # Vault untouched RFC822 message first
        self.vault.store_raw(
            ledger_store=self.ledger,
            mandant_id=mandant_id,
            dek=dek,
            dek_version=dek_version,
            raw_bytes=raw_eml_bytes,
            source_channel="imap_email",
            filename=filename,
            mime_type="message/rfc822",
            actor=actor,
        )
        docs: list[DocumentRecord] = []
        for att_name, att_mime, att_bytes in extract_email_invoice_attachments(raw_eml_bytes):
            docs.append(
                self.ingest_document(
                    mandant_id=mandant_id,
                    raw_bytes=att_bytes,
                    filename=att_name,
                    source_channel="imap_attachment",
                    mime_type=att_mime,
                    actor=actor,
                    auto_prebook=True,
                )
            )
        return docs

    def decrypt_document_bytes(self, mandant_id: str, doc_id: str) -> tuple[DocumentRecord, bytes, str]:
        doc = self.ledger.get_document(mandant_id, doc_id)
        if not doc:
            raise FileNotFoundError(f"Document '{doc_id}' not found.")
        dek, _ = self.get_mandant_dek(mandant_id)
        v_obj, raw = self.vault.read_raw(
            ledger_store=self.ledger,
            mandant_id=mandant_id,
            dek=dek,
            object_id=doc.vault_object_id,
        )
        return doc, raw, v_obj.mime_type

    # ------------------------------------------------------------------
    # Bank Feeds (Raw-First Vaulting + CAMT v08 Normalization)
    # ------------------------------------------------------------------

    def ingest_bank_statement(
        self,
        *,
        mandant_id: str,
        raw_bytes: bytes,
        filename: str,
        source_channel: str = "manual_upload",
        format_hint: str | None = None,
        actor: str = "system",
        actor_role: str = "finanzbuchhalter",
    ) -> CanonicalBankStatement:
        self.require_mandant(mandant_id)
        dek, dek_version = self.get_mandant_dek(mandant_id)
        # 1. Raw-first unmodified payload vaulting BEFORE parsing
        v_obj = self.vault.store_raw(
            ledger_store=self.ledger,
            mandant_id=mandant_id,
            dek=dek,
            dek_version=dek_version,
            raw_bytes=raw_bytes,
            source_channel=source_channel,
            filename=Path(filename).name or "statement.xml",
            mime_type="application/xml" if filename.lower().endswith(".xml") else "application/octet-stream",
            actor=actor,
            actor_role=actor_role,
        )
        # 2. Normalize into canonical CAMT v08 model
        stmt = self.bank_normalizer.parse(
            raw_bytes,
            filename=filename,
            vault_object_id=v_obj.object_id,
            raw_sha256=v_obj.raw_sha256,
            format_hint=format_hint,
        )
        saved = self.ledger.insert_bank_statement(mandant_id, stmt)
        self.ledger.append_audit_event(
            mandant_id=mandant_id,
            actor=actor,
            actor_role=actor_role,
            action="BANK_STATEMENT_INGESTED",
            entity_type="bank_statement",
            entity_id=saved.statement_id,
            payload={
                "source_channel": source_channel,
                "source_format": saved.source_format,
                "message_type": saved.message_type,
                "raw_sha256": saved.raw_sha256,
                "transactions_count": len(saved.transactions),
                "return_codes": [t.return_reason_code for t in saved.transactions if t.return_reason_code],
            },
        )
        return saved

    def sync_fints_connection(
        self,
        *,
        mandant_id: str,
        connection_id: str,
        pin: str,
        actor: str = "bank-sync",
    ) -> list[CanonicalBankStatement]:
        conn = self.ledger.get_bank_connection(connection_id)
        if not conn or conn["mandant_id"] != mandant_id or conn["protocol"] != "fints":
            raise FileNotFoundError(f"FinTS connection '{connection_id}' not found for Mandant.")
        raw_docs = self.fints.fetch_raw_documents(
            blz=conn["bank_code"],
            user_id=conn["user_id"],
            pin=pin,
            endpoint_url=conn["endpoint_url"],
            iban=conn.get("iban") or None,
        )
        statements = [
            self.ingest_bank_statement(
                mandant_id=mandant_id,
                raw_bytes=raw_bytes,
                filename=fname,
                source_channel="fints_3_0",
                actor=actor,
            )
            for fname, raw_bytes in raw_docs
        ]
        self.ledger.update_bank_connection_sync(connection_id, f"ok:{len(statements)}_statements")
        return statements

    def sync_ebics_connection(
        self,
        *,
        mandant_id: str,
        connection_id: str,
        passphrase: str,
        order_type: str = "C53",
        actor: str = "bank-sync",
    ) -> CanonicalBankStatement:
        conn = self.ledger.get_bank_connection(connection_id)
        if not conn or conn["mandant_id"] != mandant_id or conn["protocol"] != "ebics":
            raise FileNotFoundError(f"EBICS connection '{connection_id}' not found for Mandant.")
        fname, raw_bytes = self.ebics.fetch_order(
            url=conn["endpoint_url"],
            host_id=conn["host_id"],
            partner_id=conn["partner_id"],
            user_id=conn["user_id"],
            passphrase=passphrase,
            order_type=order_type,
        )
        stmt = self.ingest_bank_statement(
            mandant_id=mandant_id,
            raw_bytes=raw_bytes,
            filename=fname,
            source_channel=f"ebics_{order_type.lower()}",
            format_hint="camt053" if order_type.upper() in {"C52", "C53", "C54"} else "mt940",
            actor=actor,
        )
        self.ledger.update_bank_connection_sync(connection_id, f"ok:{order_type}")
        return stmt

    # ------------------------------------------------------------------
    # Pre-Booking, Human Approval Queue, Override Learning & StBerG Enforcement
    # ------------------------------------------------------------------

    def prebook_document(self, mandant_id: str, doc_id: str, proposed_by: str = "prebooking-engine") -> JournalEntry:
        mandant = self.require_mandant(mandant_id)
        doc = self.ledger.get_document(mandant_id, doc_id)
        if not doc:
            raise FileNotFoundError(f"Document '{doc_id}' not found.")
        return self.prebooking.propose_for_document(
            ledger_store=self.ledger,
            mandant=mandant,
            doc=doc,
            proposed_by=proposed_by,
        )

    def prebook_bank_transaction(self, mandant_id: str, tx_id: str, proposed_by: str = "prebooking-engine") -> JournalEntry:
        mandant = self.require_mandant(mandant_id)
        tx = self.ledger.get_bank_transaction(mandant_id, tx_id)
        if not tx:
            raise FileNotFoundError(f"Bank transaction '{tx_id}' not found.")
        return self.prebooking.propose_for_bank_transaction(
            ledger_store=self.ledger,
            mandant=mandant,
            tx=tx,
            proposed_by=proposed_by,
        )

    def create_draft_entry(
        self,
        *,
        mandant_id: str,
        payload: DraftEntryCreate,
        proposed_by: str = "advisor",
        proposal_source: str = "manual",
    ) -> JournalEntry:
        self.require_mandant(mandant_id)
        gross = payload.gross_amount_cents
        net = payload.net_amount_cents
        vat = payload.vat_amount_cents
        if net is None or vat is None:
            if payload.datev_tax_key in {"9", "3"}:
                net = int((Decimal(gross) / Decimal("1.19")).quantize(Decimal("1")))
                vat = gross - net
            elif payload.datev_tax_key in {"8", "2"}:
                net = int((Decimal(gross) / Decimal("1.07")).quantize(Decimal("1")))
                vat = gross - net
            else:
                net = gross
                vat = 0
        doc_sha = None
        if payload.document_id:
            doc = self.ledger.get_document(mandant_id, payload.document_id)
            doc_sha = doc.raw_sha256 if doc else None

        batch = self.ledger.get_or_create_open_batch(mandant_id, payload.entry_date)
        entry = JournalEntry(
            entry_id=f"je_{os.urandom(6).hex()}",
            posting_batch_id=batch.batch_id,
            entry_date=payload.entry_date[:10],
            document_id=payload.document_id,
            document_sha256=doc_sha,
            bank_tx_id=payload.bank_tx_id,
            booking_text=payload.booking_text[:120],
            currency=payload.currency,
            gross_amount_cents=gross,
            net_amount_cents=net,
            vat_amount_cents=vat,
            vat_rate=payload.vat_rate,
            datev_tax_key=payload.datev_tax_key,
            debit_account=payload.debit_account,
            credit_account=payload.credit_account,
            status="pending_approval",
            proposal_source=proposal_source,  # type: ignore[arg-type]
            confidence=0.5,
            is_locked=False,
            proposed_by=proposed_by,
        )
        saved = self.ledger.insert_journal_entry(mandant_id, entry)
        self.ledger.append_audit_event(
            mandant_id=mandant_id,
            actor=proposed_by,
            actor_role="mcp_agent" if proposal_source == "mcp_draft" else "finanzbuchhalter",
            action="DRAFT_ENTRY_CREATED",
            entity_type="journal_entry",
            entity_id=saved.entry_id,
            payload={"proposal_source": proposal_source, "gross_amount_cents": gross},
        )
        return saved

    def list_queue(self, mandant_id: str) -> list[JournalEntry]:
        return self.ledger.list_journal_entries(mandant_id, status="pending_approval")

    def approve_entry(
        self,
        *,
        mandant_id: str,
        entry_id: str,
        decision: ApprovalDecision,
        actor: str,
    ) -> dict[str, Any]:
        if decision.actor_role not in _HUMAN_APPROVER_ROLES:
            raise StBerGPolicyError(
                f"Role '{decision.actor_role}' is not authorized to approve entries (§ 3 / § 57 Abs. 1 StBerG)."
            )
        orig = self.ledger.get_journal_entry(mandant_id, entry_id)
        if not orig:
            raise FileNotFoundError(f"Entry '{entry_id}' not found.")
        if orig.is_locked:
            raise GoBDError(f"Entry '{entry_id}' is locked (festgeschrieben).")
        if orig.requires_mismatch_review and not decision.acknowledge_mismatch:
            raise GoBDError(
                "PDF-vs-XML total mismatch detected. Human reviewer must explicitly set acknowledge_mismatch=true."
            )

        new_debit = decision.debit_account or orig.debit_account
        new_credit = decision.credit_account or orig.credit_account
        new_tax_key = decision.datev_tax_key if decision.datev_tax_key is not None else orig.datev_tax_key
        new_text = decision.booking_text or orig.booking_text

        learned_rule: PrebookingRule | None = None
        if decision.save_override_rule:
            learned_rule = self.prebooking.learn_rule_from_override(
                ledger_store=self.ledger,
                mandant_id=mandant_id,
                original_entry=orig,
                debit_account=new_debit,
                credit_account=new_credit,
                datev_tax_key=new_tax_key,
                actor=actor,
                actor_role=decision.actor_role,
            )

        updated = self.ledger.update_unlocked_entry(
            mandant_id,
            entry_id,
            {
                "debit_account": new_debit,
                "credit_account": new_credit,
                "datev_tax_key": new_tax_key,
                "booking_text": new_text,
                "status": "approved",
                "approved_by": actor,
                "approved_by_role": decision.actor_role,
                "approved_at": datetime.now(timezone.utc).isoformat(),
                "requires_mismatch_review": 0 if decision.acknowledge_mismatch else int(orig.requires_mismatch_review),
            },
        )
        self.ledger.append_audit_event(
            mandant_id=mandant_id,
            actor=actor,
            actor_role=decision.actor_role,
            action="JOURNAL_ENTRY_APPROVED",
            entity_type="journal_entry",
            entity_id=entry_id,
            payload={
                "debit_account": new_debit,
                "credit_account": new_credit,
                "datev_tax_key": new_tax_key,
                "override_rule_id": learned_rule.rule_id if learned_rule else None,
            },
        )
        return {
            "entry": updated.model_dump(),
            "learned_rule": learned_rule.model_dump() if learned_rule else None,
        }

    def reject_entry(self, *, mandant_id: str, entry_id: str, actor: str, actor_role: str = "steuerberater", reason: str = "") -> JournalEntry:
        if actor_role not in _HUMAN_APPROVER_ROLES:
            raise StBerGPolicyError("Only qualified professionals may reject postings.")
        updated = self.ledger.update_unlocked_entry(mandant_id, entry_id, {"status": "rejected"})
        self.ledger.append_audit_event(
            mandant_id=mandant_id,
            actor=actor,
            actor_role=actor_role,
            action="JOURNAL_ENTRY_REJECTED",
            entity_type="journal_entry",
            entity_id=entry_id,
            payload={"reason": reason},
        )
        return updated

    def lock_batch(self, *, mandant_id: str, batch_id: str, actor: str, actor_role: str = "steuerberater") -> PostingBatch:
        if actor_role not in _HUMAN_APPROVER_ROLES:
            raise StBerGPolicyError("Only qualified professionals may execute Festschreibung batch locking.")
        return self.ledger.lock_posting_batch(
            mandant_id=mandant_id,
            batch_id=batch_id,
            actor=actor,
            actor_role=actor_role,
        )

    def reverse_entry(self, *, mandant_id: str, entry_id: str, req: ReversalRequest, actor: str) -> JournalEntry:
        if req.actor_role not in _HUMAN_APPROVER_ROLES:
            raise StBerGPolicyError("Only qualified professionals may create Generalumkehrbuchung reversal entries.")
        return self.ledger.create_reversal_entry(
            mandant_id=mandant_id,
            original_entry_id=entry_id,
            reason=req.reason,
            actor=actor,
            actor_role=req.actor_role,
        )

    def create_rule(self, *, mandant_id: str, payload: PrebookingRuleCreate, actor: str) -> PrebookingRule:
        self.require_mandant(mandant_id)
        rule = PrebookingRule(
            rule_id=f"rule_{os.urandom(6).hex()}",
            rule_family_id=f"rf_{os.urandom(5).hex()}",
            version=1,
            is_active=True,
            priority=payload.priority,
            match_iban=payload.match_iban,
            match_vendor=payload.match_vendor,
            match_vat_id=payload.match_vat_id,
            match_mcc=payload.match_mcc,
            match_pattern=payload.match_pattern,
            match_return_code=payload.match_return_code,
            debit_account=payload.debit_account,
            credit_account=payload.credit_account,
            datev_tax_key=payload.datev_tax_key,
            booking_text_template=payload.booking_text_template,
            created_by=actor,
            source="manual",
        )
        saved = self.ledger.insert_rule(mandant_id, rule)
        self.ledger.append_audit_event(
            mandant_id=mandant_id,
            actor=actor,
            actor_role="steuerberater",
            action="PREBOOKING_RULE_CREATED",
            entity_type="prebooking_rule",
            entity_id=saved.rule_id,
            payload=saved.model_dump(),
        )
        return saved

    def export_datev_csv(self, mandant_id: str, batch_id: str, actor: str = "advisor") -> tuple[str, bytes]:
        mandant = self.require_mandant(mandant_id)
        batch = self.ledger.get_batch(mandant_id, batch_id)
        if not batch:
            raise FileNotFoundError(f"Batch '{batch_id}' not found.")
        entries = self.ledger.list_journal_entries(mandant_id, batch_id=batch_id)
        csv_bytes = self.datev.build_extf_csv(mandant=mandant, batch=batch, entries=entries, actor=actor)
        fname = f"EXTF_{mandant.beraternummer}_{mandant.mandantennummer}_{batch.period_year}{batch.period_month:02d}.csv"
        return fname, csv_bytes

    def export_datev_zip(self, mandant_id: str, batch_id: str, actor: str = "advisor", actor_role: str = "steuerberater") -> tuple[str, bytes]:
        mandant = self.require_mandant(mandant_id)
        batch = self.ledger.get_batch(mandant_id, batch_id)
        if not batch:
            raise FileNotFoundError(f"Batch '{batch_id}' not found.")
        dek, _ = self.get_mandant_dek(mandant_id)
        return self.datev.export_batch_zip(
            ledger_store=self.ledger,
            vault=self.vault,
            dek=dek,
            mandant=mandant,
            batch=batch,
            actor=actor,
            actor_role=actor_role,
        )

    def get_ustva(self, mandant_id: str, year: int, month: int) -> dict[str, Any]:
        mandant = self.require_mandant(mandant_id)
        entries = self.ledger.list_journal_entries(mandant_id, limit=5000)
        summary = self.ustva.compute_summary(mandant=mandant, entries=entries, year=year, month=month)
        summary["draft_xml"] = self.ustva.build_draft_xml(summary)
        return summary

    def verify_gobd_integrity(self, mandant_id: str) -> dict[str, Any]:
        self.require_mandant(mandant_id)
        return self.ledger.verify_gobd_chains(mandant_id)
