"""Perfient Book Keeper FastAPI Router.

Mounted dynamically by PerfientOS AppManager at /api/book-keeper.
Reuses:
- core.sdk (auth, storage, settings)
- core.apps.secrets_store (encrypted FinTS/EBICS credential vault)
- communication-hub (IMAP account reuse for invoice mailbox collection)
- core.apps.files_policy (safe File Manager path checks where applicable)
"""
from __future__ import annotations

import imaplib
import os
import ssl
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

_APP_ROOT = Path(__file__).resolve().parent.parent
if str(_APP_ROOT) not in sys.path:
    sys.path.insert(0, str(_APP_ROOT))

from book_keeper.models import (  # noqa: E402
    ApprovalDecision,
    DraftEntryCreate,
    GoBDError,
    GoBDIntegrityError,
    MandantCreate,
    MandantIngestionConfigUpdate,
    OfflinePolicyError,
    PrebookingRuleCreate,
    ReversalRequest,
    StBerGPolicyError,
    VaultLockedError,
)
from book_keeper.service import BookKeeperService  # noqa: E402
from core.sdk import get_sdk  # noqa: E402

sdk = get_sdk("book-keeper")
router = APIRouter(prefix="/api/book-keeper", tags=["book-keeper"])

MASKED_SECRET = "******"

_APP_STORAGE = sdk.storage.get_app_dir()
service = BookKeeperService(
    base_dir=Path(os.environ.get("BOOKKEEPER_DATA_DIR", str(_APP_STORAGE / "state"))),
    vault_root=Path(os.environ.get("BOOKKEEPER_VAULT_ROOT", str(_APP_STORAGE / "vault"))),
    watch_root=Path(os.environ.get("BOOKKEEPER_WATCH_ROOT", str(_APP_STORAGE / "watch"))),
    export_root=Path(os.environ.get("BOOKKEEPER_EXPORT_ROOT", str(_APP_STORAGE / "exports"))),
)


def _require_user(request: Request) -> str:
    return sdk.auth.require_user(request)


def _handle_err(exc: Exception) -> HTTPException:
    if isinstance(exc, FileNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, VaultLockedError):
        return HTTPException(status_code=423, detail=str(exc))
    if isinstance(exc, (GoBDError, GoBDIntegrityError)):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, (StBerGPolicyError, OfflinePolicyError)):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=str(exc))


class VaultInitRequest(BaseModel):
    passphrase: str = Field(min_length=8, max_length=256)
    seal_with_tpm: bool = False


class VaultUnlockRequest(BaseModel):
    passphrase: str | None = None
    use_tpm: bool = False


class RejectRequest(BaseModel):
    reason: str = ""
    actor_role: str = "steuerberater"


class BankConnectionCreate(BaseModel):
    protocol: str = Field(pattern=r"^(fints|ebics)$")
    label: str = Field(min_length=1, max_length=120)
    endpoint_url: str = ""
    bank_code: str = ""
    user_id: str = ""
    partner_id: str = ""
    host_id: str = ""
    iban: str = ""
    secret_value: str = ""


class BankSyncRequest(BaseModel):
    connection_id: str
    order_type: str = "C53"
    secret_override: str | None = None


class LockBatchRequest(BaseModel):
    actor_role: str = "steuerberater"


class DraftUpdateRequest(BaseModel):
    debit_account: str | None = None
    credit_account: str | None = None
    datev_tax_key: str | None = None
    booking_text: str | None = None


class ImapSyncRequest(BaseModel):
    account_id: str | None = None
    folder: str | None = None
    limit: int = Field(default=20, ge=1, le=100)


# ------------------------------------------------------------------
# Status & Vault (TPM 2.0 + Advisor Passphrase Recovery)
# ------------------------------------------------------------------


@router.get("/status")
def get_status(request: Request):
    _require_user(request)
    return {
        "app": "book-keeper",
        "status": "online",
        "offline_only": True,
        "agent": "buchhaltungs-assistent",
        "stberg_notice": "Human sign-off required (§ 2 Abs. 3, § 3, § 6 Abs. 1 Nr. 1, § 57 Abs. 1 StBerG).",
        "vault": service.key_manager.status(),
        "mandanten_count": len(service.list_mandanten()),
    }


@router.get("/vault/status")
def vault_status(request: Request):
    _require_user(request)
    return service.key_manager.status()


@router.post("/vault/initialize")
def vault_initialize(payload: VaultInitRequest, request: Request):
    _require_user(request)
    try:
        return service.key_manager.initialize(payload.passphrase, seal_with_tpm=payload.seal_with_tpm)
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.post("/vault/unlock")
def vault_unlock(payload: VaultUnlockRequest, request: Request):
    _require_user(request)
    try:
        if payload.use_tpm:
            return service.key_manager.unlock_with_tpm()
        if not payload.passphrase:
            raise ValueError("Provide advisor recovery passphrase or set use_tpm=true.")
        return service.key_manager.unlock_with_passphrase(payload.passphrase)
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.post("/vault/lock")
def vault_lock(request: Request):
    _require_user(request)
    return service.key_manager.lock()


# ------------------------------------------------------------------
# Mandanten Management (Isolated per-Mandant Schemas/DBs & DEKs)
# ------------------------------------------------------------------


@router.get("/mandanten")
def list_mandanten(request: Request):
    _require_user(request)
    return {"mandanten": [m.model_dump() for m in service.list_mandanten()]}


@router.post("/mandanten", status_code=201)
def create_mandant(payload: MandantCreate, request: Request):
    user = _require_user(request)
    try:
        return service.create_mandant(payload, actor=user).model_dump()
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.get("/mandanten/{mandant_id}")
def get_mandant(mandant_id: str, request: Request):
    _require_user(request)
    try:
        return service.require_mandant(mandant_id).model_dump()
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.get("/mandanten/{mandant_id}/status")
def get_mandant_status(mandant_id: str, request: Request):
    _require_user(request)
    try:
        return service.get_mandant_status(mandant_id)
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.put("/mandanten/{mandant_id}/ingestion-config")
def update_mandant_ingestion_config(
    mandant_id: str,
    payload: MandantIngestionConfigUpdate,
    request: Request,
):
    user = _require_user(request)
    try:
        return service.update_mandant_ingestion_config(mandant_id, payload, actor=user).model_dump()
    except Exception as exc:
        raise _handle_err(exc) from exc


# ------------------------------------------------------------------
# Integrations Discovery (Communication Hub IMAP & File Manager Folders)
# ------------------------------------------------------------------


@router.get("/integrations/imap-accounts")
def list_comm_hub_imap_accounts(request: Request):
    """List email/IMAP accounts configured in Communication Hub (no passwords exposed)."""
    _require_user(request)
    try:
        from core.apps.manager import app_manager

        comm = app_manager.get_app_module("communication-hub")
        if comm is None or not hasattr(comm, "list_email_accounts_direct"):
            return {
                "available": False,
                "accounts": [],
                "message": "Communication Hub ist nicht aktiv oder bietet keine Kontenliste.",
            }
        resp = comm.list_email_accounts_direct()
        raw_accounts = resp.get("accounts") or []
        sanitized: list[dict[str, Any]] = []
        for a in raw_accounts:
            imap_host = str(a.get("imap_hostname") or "").strip()
            sanitized.append(
                {
                    "id": str(a.get("id") or ""),
                    "label": str(a.get("label") or a.get("sender_email") or a.get("id") or ""),
                    "sender_email": str(a.get("sender_email") or ""),
                    "provider": str(a.get("provider") or "custom"),
                    "imap_hostname": imap_host,
                    "imap_port": int(a.get("imap_port") or 993),
                    "imap_use_ssl": bool(a.get("imap_use_ssl", True)),
                    "imap_folder": str(a.get("imap_folder") or "INBOX"),
                    "is_default": bool(a.get("is_default", False)),
                    "imap_configured": bool(imap_host),
                }
            )
        return {
            "available": True,
            "accounts": sanitized,
            "message": "" if sanitized else "Keine E-Mail-Konten im Communication Hub gefunden.",
        }
    except Exception as exc:
        return {"available": False, "accounts": [], "message": str(exc)}


@router.get("/integrations/folders")
def list_watchable_folders(request: Request, path: str = Query(default=".")):
    """List watchable directories from File Manager (with fallback to Book Keeper watch_root)."""
    _require_user(request)
    default_watch_root = str(service.watch_root.resolve())
    try:
        from core.apps.files_policy import resolve_file_manager_path

        resolved = resolve_file_manager_path(path, require_write=False)
        folders: list[dict[str, Any]] = []
        if resolved.is_virtual_root:
            for r in resolved.roots:
                folders.append(
                    {
                        "name": r.label,
                        "path": r.key,
                        "writable": bool(r.writable),
                    }
                )
        elif resolved.fs_path is not None and resolved.fs_path.is_dir():
            is_multi = len(resolved.roots) > 1
            rk = (resolved.root.key.rstrip("/") or "/") if resolved.root else ""
            for child in sorted(resolved.fs_path.iterdir(), key=lambda p: p.name.lower()):
                if not child.is_dir() or child.is_symlink():
                    continue
                if child.name in {".trash", ".perfient"} or child.name.startswith("."):
                    continue
                if resolved.virtual_path == ".":
                    child_vpath = f"/{child.name}" if (resolved.root and resolved.root.is_os and rk == "/") else child.name
                else:
                    child_vpath = f"{resolved.virtual_path.rstrip('/')}/{child.name}"
                if is_multi and rk and not resolved.virtual_path.startswith(rk):
                    child_vpath = f"{rk.rstrip('/')}/{child.name}"
                folders.append(
                    {
                        "name": child.name,
                        "path": child_vpath,
                        "writable": bool(resolved.writable),
                    }
                )
        return {
            "source": "file_manager",
            "path": resolved.virtual_path,
            "parent": resolved.parent,
            "breadcrumbs": resolved.breadcrumbs,
            "folders": folders,
            "default_watch_root": default_watch_root,
        }
    except Exception:
        # Standalone fallback: browse inside service.watch_root
        root_res = service.watch_root.resolve()
        root_res.mkdir(parents=True, exist_ok=True)
        raw_rel = (path or ".").strip().replace("\\", "/")
        if raw_rel in {"", ".", "/"}:
            target = root_res
            vpath = "."
            parent = None
        else:
            from pathlib import PurePosixPath

            parts = [p for p in PurePosixPath(raw_rel).parts if p not in {"", ".", "/"}]
            if any(p == ".." for p in parts):
                raise HTTPException(status_code=400, detail="Path traversal is forbidden.")
            target = root_res.joinpath(*parts).resolve()
            if target != root_res and not target.is_relative_to(root_res):
                raise HTTPException(status_code=403, detail="Path outside watch root.")
            vpath = "/".join(parts)
            parent = "/".join(parts[:-1]) or "."
        folders = []
        if target.is_dir():
            for child in sorted(target.iterdir(), key=lambda p: p.name.lower()):
                if child.is_dir() and not child.is_symlink() and not child.name.startswith("."):
                    folders.append(
                        {
                            "name": child.name,
                            "path": str(child.resolve()),
                            "writable": True,
                        }
                    )
        return {
            "source": "watch_root",
            "path": vpath,
            "parent": parent,
            "breadcrumbs": [{"label": "Watch Root", "path": "."}],
            "folders": folders,
            "default_watch_root": default_watch_root,
        }


# ------------------------------------------------------------------
# Chart of Accounts, MCC Mappings & DATEV Steuerschlüssel
# ------------------------------------------------------------------


@router.get("/accounts/{chart}")
def list_accounts(chart: str, request: Request, q: str = ""):
    _require_user(request)
    try:
        return {"chart": chart.upper(), "accounts": service.coa.search(chart, q)}
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.get("/mcc-mappings")
def list_mcc_mappings(request: Request):
    _require_user(request)
    return {"mappings": service.coa.list_mcc_mappings()}


@router.get("/datev-tax-keys")
def list_datev_tax_keys(request: Request):
    _require_user(request)
    return {"tax_keys": service.coa.list_tax_keys()}


# ------------------------------------------------------------------
# Documents & E-Invoices (Upload, Watch Folder, Communication Hub IMAP)
# ------------------------------------------------------------------


@router.post("/mandanten/{mandant_id}/documents/upload", status_code=201)
async def upload_document(
    mandant_id: str,
    request: Request,
    file: UploadFile = File(...),
    auto_prebook: bool = Form(True),
):
    user = _require_user(request)
    raw = await file.read()
    try:
        doc = service.ingest_document(
            mandant_id=mandant_id,
            raw_bytes=raw,
            filename=file.filename or "upload.pdf",
            source_channel="web_upload",
            mime_type=file.content_type,
            actor=user,
            auto_prebook=auto_prebook,
        )
        return doc.model_dump()
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.post("/mandanten/{mandant_id}/documents/scan-watch-folder")
def scan_watch_folder(mandant_id: str, request: Request):
    user = _require_user(request)
    try:
        return service.scan_watch_folder(mandant_id, actor=user)
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.post("/mandanten/{mandant_id}/documents/sync-imap")
def sync_imap_documents(mandant_id: str, payload: ImapSyncRequest, request: Request):
    """Reuse Communication Hub IMAP account configuration to pull invoice attachments into GoBD vault."""
    user = _require_user(request)
    try:
        mandant = service.require_mandant(mandant_id)
        from core.apps.manager import app_manager

        comm = app_manager.get_app_module("communication-hub")
        if comm is None or not hasattr(comm, "list_email_accounts_direct"):
            raise ValueError("Communication Hub is not active; configure IMAP accounts in Communication Hub first.")
        accts_resp = comm.list_email_accounts_direct()
        accounts = accts_resp.get("accounts") or []
        target_id = payload.account_id or mandant.imap_account_id
        if target_id:
            acct = next((a for a in accounts if a.get("id") == target_id), None)
        else:
            acct = next(
                (a for a in accounts if a.get("is_default") and a.get("imap_hostname")),
                next((a for a in accounts if a.get("imap_hostname")), None),
            )
        if not acct:
            raise ValueError(
                "Kein passendes IMAP-Konto konfiguriert. Bitte zuerst ein Konto unter 'Belegquellen konfigurieren' "
                "auswählen oder im Communication Hub einrichten."
            )

        host = acct.get("imap_hostname") or ""
        port = int(acct.get("imap_port") or 993)
        use_ssl = bool(acct.get("imap_use_ssl", True))
        username = acct.get("username") or ""
        password = acct.get("password") or ""
        imap_folder = (payload.folder or mandant.imap_folder or acct.get("imap_folder") or "INBOX").strip() or "INBOX"
        if password == MASKED_SECRET and hasattr(comm, "_get_email_account_by_id"):
            full_acct = comm._get_email_account_by_id(acct.get("id"))
            if full_acct:
                password = full_acct.get("password") or ""

        if not host:
            raise ValueError(f"IMAP hostname not configured for account '{acct.get('label')}'.")

        if use_ssl:
            client = imaplib.IMAP4_SSL(host, port, ssl_context=ssl.create_default_context(), timeout=15)
        else:
            client = imaplib.IMAP4(host, port, timeout=15)
        ingested_docs: list[dict[str, Any]] = []
        try:
            if username and password and password != MASKED_SECRET:
                client.login(username, password)
            client.select(imap_folder, readonly=True)
            status, data = client.search(None, "ALL")
            if status == "OK" and data and data[0]:
                msg_nums = data[0].split()[-payload.limit :]
                for num in msg_nums:
                    s2, mdata = client.fetch(num, "(RFC822)")
                    if s2 != "OK":
                        continue
                    for part in mdata:
                        if isinstance(part, tuple) and len(part) >= 2:
                            docs = service.ingest_raw_eml(
                                mandant_id=mandant_id,
                                raw_eml_bytes=part[1],
                                filename=f"imap_{num.decode('ascii', errors='ignore')}.eml",
                                actor=user,
                            )
                            ingested_docs.extend(d.model_dump() for d in docs)
        finally:
            try:
                client.logout()
            except Exception:
                pass
        return {"account_id": acct.get("id"), "folder": imap_folder, "ingested_count": len(ingested_docs), "documents": ingested_docs}
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.get("/mandanten/{mandant_id}/documents")
def list_documents(mandant_id: str, request: Request):
    _require_user(request)
    try:
        return {"documents": [d.model_dump() for d in service.ledger.list_documents(mandant_id)]}
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.get("/mandanten/{mandant_id}/documents/{doc_id}")
def get_document(mandant_id: str, doc_id: str, request: Request):
    _require_user(request)
    doc = service.ledger.get_document(mandant_id, doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    return doc.model_dump()


@router.get("/mandanten/{mandant_id}/documents/{doc_id}/preview")
def preview_document(mandant_id: str, doc_id: str, request: Request):
    _require_user(request)
    try:
        doc, raw, mime_type = service.decrypt_document_bytes(mandant_id, doc_id)
        return Response(
            content=raw,
            media_type=mime_type,
            headers={"Content-Disposition": f'inline; filename="{doc.original_filename}"'},
        )
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.get("/mandanten/{mandant_id}/documents/{doc_id}/verify")
def verify_document(mandant_id: str, doc_id: str, request: Request):
    _require_user(request)
    try:
        doc = service.ledger.get_document(mandant_id, doc_id)
        if not doc:
            raise FileNotFoundError(f"Document '{doc_id}' not found.")
        dek, _ = service.get_mandant_dek(mandant_id)
        return service.vault.verify_object(
            ledger_store=service.ledger,
            mandant_id=mandant_id,
            dek=dek,
            object_id=doc.vault_object_id,
        )
    except Exception as exc:
        raise _handle_err(exc) from exc


# ------------------------------------------------------------------
# Bank Feeds (FinTS 3.0, EBICS, CAMT v08, MT940, PAIN.001, OFX, CSV, PDF)
# ------------------------------------------------------------------


@router.post("/mandanten/{mandant_id}/bank/upload", status_code=201)
async def upload_bank_statement(
    mandant_id: str,
    request: Request,
    file: UploadFile = File(...),
    format_hint: str | None = Form(None),
):
    user = _require_user(request)
    raw = await file.read()
    try:
        stmt = service.ingest_bank_statement(
            mandant_id=mandant_id,
            raw_bytes=raw,
            filename=file.filename or "statement.xml",
            source_channel="manual_upload",
            format_hint=format_hint or None,
            actor=user,
        )
        return stmt.model_dump()
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.get("/mandanten/{mandant_id}/bank/statements")
def list_bank_statements(mandant_id: str, request: Request):
    _require_user(request)
    try:
        return {"statements": [s.model_dump() for s in service.ledger.list_bank_statements(mandant_id)]}
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.get("/mandanten/{mandant_id}/bank/transactions")
def list_bank_transactions(mandant_id: str, request: Request):
    _require_user(request)
    try:
        return {"transactions": [t.model_dump() for t in service.ledger.list_bank_transactions(mandant_id)]}
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.post("/mandanten/{mandant_id}/bank/connections", status_code=201)
def create_bank_connection(mandant_id: str, payload: BankConnectionCreate, request: Request):
    _require_user(request)
    try:
        service.require_mandant(mandant_id)
        secret_ref = f"bank_{mandant_id}_{payload.protocol}_{os.urandom(4).hex()}"
        if payload.secret_value:
            from core.apps.secrets_store import set_app_secrets

            set_app_secrets("book-keeper", {secret_ref: payload.secret_value})
        rec = service.ledger.save_bank_connection(
            {
                "mandant_id": mandant_id,
                "protocol": payload.protocol,
                "label": payload.label,
                "endpoint_url": payload.endpoint_url,
                "bank_code": payload.bank_code,
                "user_id": payload.user_id,
                "partner_id": payload.partner_id,
                "host_id": payload.host_id,
                "iban": payload.iban,
                "secret_key_ref": secret_ref,
            }
        )
        rec["secret_configured"] = bool(payload.secret_value)
        rec["secret_value"] = MASKED_SECRET if payload.secret_value else ""
        return rec
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.get("/mandanten/{mandant_id}/bank/connections")
def list_bank_connections(mandant_id: str, request: Request):
    _require_user(request)
    try:
        conns = service.ledger.list_bank_connections(mandant_id)
        for c in conns:
            c["secret_value"] = MASKED_SECRET
        return {"connections": conns}
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.post("/mandanten/{mandant_id}/bank/sync")
def sync_bank_connection(mandant_id: str, payload: BankSyncRequest, request: Request):
    user = _require_user(request)
    try:
        conn = service.ledger.get_bank_connection(payload.connection_id)
        if not conn or conn["mandant_id"] != mandant_id:
            raise FileNotFoundError("Bank connection not found.")
        secret = payload.secret_override or ""
        if not secret:
            from core.apps.secrets_store import get_app_secrets_decrypted

            secret = get_app_secrets_decrypted("book-keeper").get(conn["secret_key_ref"], "")
        if conn["protocol"] == "fints":
            stmts = service.sync_fints_connection(
                mandant_id=mandant_id,
                connection_id=payload.connection_id,
                pin=secret,
                actor=user,
            )
            return {"statements": [s.model_dump() for s in stmts]}
        stmt = service.sync_ebics_connection(
            mandant_id=mandant_id,
            connection_id=payload.connection_id,
            passphrase=secret,
            order_type=payload.order_type,
            actor=user,
        )
        return {"statements": [stmt.model_dump()]}
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.post("/mandanten/{mandant_id}/bank/match")
def match_receipts(mandant_id: str, request: Request):
    _require_user(request)
    try:
        return {"matches": service.prebooking.match_receipts_to_bank(ledger_store=service.ledger, mandant_id=mandant_id)}
    except Exception as exc:
        raise _handle_err(exc) from exc


# ------------------------------------------------------------------
# Pre-Booking & Human Approval Queue
# ------------------------------------------------------------------


@router.post("/mandanten/{mandant_id}/prebook/document/{doc_id}", status_code=201)
def prebook_document(mandant_id: str, doc_id: str, request: Request):
    user = _require_user(request)
    try:
        return service.prebook_document(mandant_id, doc_id, proposed_by=user).model_dump()
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.post("/mandanten/{mandant_id}/prebook/transaction/{tx_id}", status_code=201)
def prebook_transaction(mandant_id: str, tx_id: str, request: Request):
    user = _require_user(request)
    try:
        return service.prebook_bank_transaction(mandant_id, tx_id, proposed_by=user).model_dump()
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.post("/mandanten/{mandant_id}/drafts", status_code=201)
def create_draft(mandant_id: str, payload: DraftEntryCreate, request: Request):
    user = _require_user(request)
    try:
        return service.create_draft_entry(mandant_id=mandant_id, payload=payload, proposed_by=user).model_dump()
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.get("/mandanten/{mandant_id}/queue")
def list_approval_queue(mandant_id: str, request: Request):
    _require_user(request)
    try:
        return {"queue": [e.model_dump() for e in service.list_queue(mandant_id)]}
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.post("/mandanten/{mandant_id}/queue/{entry_id}/approve")
def approve_queue_entry(mandant_id: str, entry_id: str, decision: ApprovalDecision, request: Request):
    user = _require_user(request)
    try:
        return service.approve_entry(mandant_id=mandant_id, entry_id=entry_id, decision=decision, actor=user)
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.post("/mandanten/{mandant_id}/queue/{entry_id}/reject")
def reject_queue_entry(mandant_id: str, entry_id: str, payload: RejectRequest, request: Request):
    user = _require_user(request)
    try:
        return service.reject_entry(
            mandant_id=mandant_id,
            entry_id=entry_id,
            actor=user,
            actor_role=payload.actor_role,
            reason=payload.reason,
        ).model_dump()
    except Exception as exc:
        raise _handle_err(exc) from exc


# ------------------------------------------------------------------
# Batches, Festschreibung Immutability & Generalumkehrbuchung
# ------------------------------------------------------------------


@router.get("/mandanten/{mandant_id}/batches")
def list_batches(mandant_id: str, request: Request):
    _require_user(request)
    try:
        return {"batches": [b.model_dump() for b in service.ledger.list_batches(mandant_id)]}
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.get("/mandanten/{mandant_id}/entries")
def list_entries(mandant_id: str, request: Request, status: str | None = None, batch_id: str | None = None):
    _require_user(request)
    try:
        return {"entries": [e.model_dump() for e in service.ledger.list_journal_entries(mandant_id, status=status, batch_id=batch_id)]}
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.put("/mandanten/{mandant_id}/entries/{entry_id}")
def update_entry(mandant_id: str, entry_id: str, payload: DraftUpdateRequest, request: Request):
    _require_user(request)
    try:
        updates = {k: v for k, v in payload.model_dump().items() if v is not None}
        return service.ledger.update_unlocked_entry(mandant_id, entry_id, updates).model_dump()
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.delete("/mandanten/{mandant_id}/entries/{entry_id}")
def delete_entry(mandant_id: str, entry_id: str, request: Request):
    _require_user(request)
    try:
        service.ledger.delete_unlocked_entry(mandant_id, entry_id)
        return {"deleted": entry_id}
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.post("/mandanten/{mandant_id}/batches/{batch_id}/lock")
def lock_batch(mandant_id: str, batch_id: str, payload: LockBatchRequest, request: Request):
    user = _require_user(request)
    try:
        return service.lock_batch(mandant_id=mandant_id, batch_id=batch_id, actor=user, actor_role=payload.actor_role).model_dump()
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.post("/mandanten/{mandant_id}/entries/{entry_id}/reverse", status_code=201)
def reverse_entry(mandant_id: str, entry_id: str, payload: ReversalRequest, request: Request):
    user = _require_user(request)
    try:
        return service.reverse_entry(mandant_id=mandant_id, entry_id=entry_id, req=payload, actor=user).model_dump()
    except Exception as exc:
        raise _handle_err(exc) from exc


# ------------------------------------------------------------------
# Versioned Rules, DATEV EXTF Export, UStVA & GoBD Audit
# ------------------------------------------------------------------


@router.get("/mandanten/{mandant_id}/rules")
def list_rules(mandant_id: str, request: Request, include_inactive: bool = False):
    _require_user(request)
    try:
        return {"rules": [r.model_dump() for r in service.ledger.list_rules(mandant_id, active_only=not include_inactive)]}
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.post("/mandanten/{mandant_id}/rules", status_code=201)
def create_rule(mandant_id: str, payload: PrebookingRuleCreate, request: Request):
    user = _require_user(request)
    try:
        return service.create_rule(mandant_id=mandant_id, payload=payload, actor=user).model_dump()
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.get("/mandanten/{mandant_id}/batches/{batch_id}/export/datev-csv")
def download_datev_csv(mandant_id: str, batch_id: str, request: Request):
    user = _require_user(request)
    try:
        fname, csv_bytes = service.export_datev_csv(mandant_id, batch_id, actor=user)
        return Response(
            content=csv_bytes,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.get("/mandanten/{mandant_id}/batches/{batch_id}/export/datev-zip")
def download_datev_zip(mandant_id: str, batch_id: str, request: Request):
    user = _require_user(request)
    try:
        fname, zip_bytes = service.export_datev_zip(mandant_id, batch_id, actor=user)
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.get("/mandanten/{mandant_id}/ustva")
def get_ustva(mandant_id: str, request: Request, year: int = Query(...), month: int = Query(..., ge=1, le=12)):
    _require_user(request)
    try:
        return service.get_ustva(mandant_id, year, month)
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.get("/mandanten/{mandant_id}/audit")
def list_audit(mandant_id: str, request: Request, limit: int = Query(default=200, ge=1, le=1000)):
    _require_user(request)
    try:
        return {"events": [e.model_dump() for e in service.ledger.list_audit_events(mandant_id, limit=limit)]}
    except Exception as exc:
        raise _handle_err(exc) from exc


@router.get("/mandanten/{mandant_id}/gobd/verify")
def verify_gobd(mandant_id: str, request: Request):
    _require_user(request)
    try:
        return service.verify_gobd_integrity(mandant_id)
    except Exception as exc:
        raise _handle_err(exc) from exc


# ------------------------------------------------------------------
# MCP JSON-RPC 2.0 Endpoint (Strictly Read + Draft Creation Only)
# ------------------------------------------------------------------


@router.post("/mcp")
async def mcp_endpoint(request: Request):
    _require_user(request)
    body = await request.json()
    return JSONResponse(content=service.mcp.handle_request(body))


# ------------------------------------------------------------------
# Direct PerfientOS Agent Tools (Read & Draft Only — StBerG Compliant)
# ------------------------------------------------------------------


def bookkeeper_list_mandanten_direct() -> dict[str, Any]:
    return {"mandanten": [m.model_dump() for m in service.list_mandanten()]}


def bookkeeper_get_mandant_status_direct(mandant_id: str) -> dict[str, Any]:
    return service.get_mandant_status(mandant_id)


def bookkeeper_list_queue_direct(mandant_id: str) -> dict[str, Any]:
    return {"queue": [e.model_dump() for e in service.list_queue(mandant_id)]}


def bookkeeper_list_documents_direct(mandant_id: str) -> dict[str, Any]:
    return {"documents": [d.model_dump() for d in service.ledger.list_documents(mandant_id)]}


def bookkeeper_create_draft_entry_direct(
    mandant_id: str,
    entry_date: str,
    booking_text: str,
    gross_amount_cents: int,
    debit_account: str,
    credit_account: str,
    datev_tax_key: str = "0",
    document_id: str | None = None,
    bank_tx_id: str | None = None,
) -> dict[str, Any]:
    payload = DraftEntryCreate(
        entry_date=entry_date,
        booking_text=booking_text,
        gross_amount_cents=gross_amount_cents,
        debit_account=debit_account,
        credit_account=credit_account,
        datev_tax_key=datev_tax_key,
        document_id=document_id,
        bank_tx_id=bank_tx_id,
    )
    return service.create_draft_entry(
        mandant_id=mandant_id,
        payload=payload,
        proposed_by="perfient-agent",
        proposal_source="mcp_draft",
    ).model_dump()


def bookkeeper_propose_prebooking_direct(
    mandant_id: str,
    document_id: str | None = None,
    bank_tx_id: str | None = None,
) -> dict[str, Any]:
    if document_id:
        return service.prebook_document(mandant_id, document_id, proposed_by="perfient-agent").model_dump()
    if bank_tx_id:
        return service.prebook_bank_transaction(mandant_id, bank_tx_id, proposed_by="perfient-agent").model_dump()
    raise ValueError("Provide document_id or bank_tx_id.")


def bookkeeper_verify_gobd_chain_direct(mandant_id: str | None = None) -> dict[str, Any]:
    if mandant_id:
        return service.verify_gobd_integrity(mandant_id)
    results = {}
    for m in service.list_mandanten():
        results[m.mandant_id] = service.verify_gobd_integrity(m.mandant_id)
    return {"mandanten": results, "all_valid": all(v["valid"] for v in results.values())}
