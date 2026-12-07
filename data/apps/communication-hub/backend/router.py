"""
Communication Hub FastAPI Router.
Mounted dynamically at /api/communication-hub.
Supports both sending (SMTP / aiosmtplib) and reading (IMAP) emails.
"""
from __future__ import annotations
import asyncio
import email
from email.header import decode_header
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parsedate_to_datetime
import hashlib
import imaplib
import logging
import smtplib
import ssl
import sqlite3
import time
import uuid
from typing import Any, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from core.sdk import get_sdk

logger = logging.getLogger("perfient.communication_hub")
sdk = get_sdk("communication-hub")
router = APIRouter(prefix="/api/communication-hub", tags=["communication-hub"])

try:
    import aiosmtplib
    HAS_AIOSMTPLIB = True
except ImportError:
    HAS_AIOSMTPLIB = False


def _decode_mime_str(val: str | None) -> str:
    """Safely decode RFC 2047 MIME encoded-word strings into UTF-8 text."""
    if not val:
        return ""
    parts = []
    try:
        for frag, enc in decode_header(val):
            if isinstance(frag, bytes):
                parts.append(frag.decode(enc or "utf-8", errors="replace"))
            else:
                parts.append(str(frag))
    except Exception:
        return str(val)
    return "".join(parts)


def _parse_email_message(raw_bytes: bytes) -> dict[str, Any]:
    """Parse raw RFC 822 email bytes into structured metadata and content."""
    msg = email.message_from_bytes(raw_bytes)
    subject = _decode_mime_str(msg.get("Subject", "No Subject"))
    sender = _decode_mime_str(msg.get("From", "Unknown Sender"))
    recipient = _decode_mime_str(msg.get("To", ""))
    date_str = msg.get("Date", "")

    received_ts = time.time()
    if date_str:
        try:
            dt = parsedate_to_datetime(date_str)
            received_ts = dt.timestamp()
        except Exception:
            pass

    text_body = ""
    html_body = ""

    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            cdisp = str(part.get("Content-Disposition", ""))
            if "attachment" in cdisp:
                continue
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if ctype == "text/plain" and not text_body:
                text_body = decoded
            elif ctype == "text/html" and not html_body:
                html_body = decoded
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if msg.get_content_type() == "text/html":
                html_body = decoded
            else:
                text_body = decoded

    # Generate a deterministic unique ID for the email
    unique_hash = hashlib.sha256(f"{sender}_{date_str}_{subject}".encode("utf-8")).hexdigest()[:24]

    return {
        "id": unique_hash,
        "sender": sender,
        "recipient": recipient,
        "subject": subject,
        "date_str": date_str,
        "received_at": received_ts,
        "body_text": text_body.strip(),
        "body_html": html_body.strip(),
    }


class AsyncEmailSender:
    def __init__(
        self,
        hostname: str = "localhost",
        port: int = 25,
        use_tls: bool = False,
        start_tls: bool = False,
        username: Optional[str] = None,
        password: Optional[str] = None,
        validate_certs: bool = True,
        timeout: int = 15,
    ):
        self.hostname = hostname
        self.port = port
        self.use_tls = use_tls
        self.start_tls = start_tls
        self.username = username
        self.password = password
        self.validate_certs = validate_certs
        self.timeout = timeout

    def _build_message(
        self,
        sender: str,
        recipients: list[str],
        subject: str,
        body_text: str,
        body_html: Optional[str] = None,
    ) -> EmailMessage:
        msg = EmailMessage()
        msg["From"] = sender
        msg["To"] = ", ".join(recipients)
        msg["Subject"] = subject
        msg["Date"] = formatdate(localtime=True)
        domain = sender.split("@")[-1] if "@" in sender else "perfient.local"
        msg["Message-ID"] = make_msgid(domain=domain)

        msg.set_content(body_text)
        if body_html:
            msg.add_alternative(body_html, subtype="html")
        return msg

    async def send_email(
        self,
        sender: str,
        recipients: list[str],
        subject: str,
        body_text: str,
        body_html: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Dispatch email using aiosmtplib with fallback to standard library smtplib."""
        msg = self._build_message(sender, recipients, subject, body_text, body_html)

        if HAS_AIOSMTPLIB:
            is_ssl = self.use_tls or self.port == 465
            is_starttls = (self.start_tls or self.port == 587) and not is_ssl
            tls_context = None
            if is_ssl or is_starttls:
                tls_context = ssl.create_default_context()
                if not self.validate_certs:
                    tls_context.check_hostname = False
                    tls_context.verify_mode = ssl.CERT_NONE

            try:
                await aiosmtplib.send(
                    msg,
                    hostname=self.hostname,
                    port=self.port,
                    use_tls=is_ssl,
                    start_tls=is_starttls,
                    tls_context=tls_context,
                    username=self.username or None,
                    password=self.password or None,
                    timeout=self.timeout,
                )
                return True, "Email successfully dispatched."
            except Exception as exc:
                logger.warning("aiosmtplib dispatch failed (%s): %s", type(exc).__name__, exc)
                return False, f"SMTP Error ({type(exc).__name__}): {exc}"

        # Synchronous fallback executed in threadpool
        return await asyncio.to_thread(self._send_sync, msg, sender, recipients)

    def _send_sync(self, msg: EmailMessage, sender: str, recipients: list[str]) -> Tuple[bool, str]:
        try:
            # Auto-reconcile SSL vs STARTTLS based on standard port conventions:
            # Port 465: Direct SMTPS (SSL from connect)
            # Port 587: Explicit Submission (starts plaintext, upgrades via STARTTLS)
            # Port 25: Standard SMTP (plaintext, optional STARTTLS)
            is_ssl = self.use_tls or self.port == 465
            is_starttls = (self.start_tls or self.port == 587) and not is_ssl

            context = ssl.create_default_context()
            if not self.validate_certs:
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE

            if is_ssl:
                server = smtplib.SMTP_SSL(self.hostname, self.port, timeout=self.timeout, context=context)
            else:
                server = smtplib.SMTP(self.hostname, self.port, timeout=self.timeout)

            with server:
                server.ehlo_or_helo_if_needed()

                if is_starttls:
                    server.starttls(context=context)
                    # RFC 3207: Client MUST re-issue EHLO after STARTTLS negotiation
                    server.ehlo()

                if self.username and self.password:
                    clean_user = self.username.strip()
                    # Strip spaces commonly copied with Google 16-char app passwords (e.g. 'abcd efgh ijkl mnop')
                    clean_pwd = self.password.strip().replace(" ", "") if "gmail" in self.hostname.lower() else self.password.strip()
                    server.login(clean_user, clean_pwd)

                server.send_message(msg, from_addr=sender, to_addrs=recipients)
            return True, "Email successfully dispatched via standard smtplib."
        except Exception as exc:
            logger.warning("smtplib sync dispatch failed (%s): %s", type(exc).__name__, exc)
            return False, f"SMTP Error ({type(exc).__name__}): {exc}"


class EmailReceiver:
    def __init__(
        self,
        hostname: str = "localhost",
        port: int = 993,
        use_ssl: bool = True,
        username: str = "",
        password: str = "",
        timeout: int = 15,
        validate_certs: bool = True,
    ):
        self.hostname = hostname
        self.port = port
        self.use_ssl = use_ssl
        self.username = username
        self.password = password
        self.timeout = timeout
        self.validate_certs = validate_certs

    def _connect(self) -> imaplib.IMAP4:
        clean_user = self.username.strip()
        clean_pwd = self.password.strip().replace(" ", "") if "gmail" in self.hostname.lower() else self.password.strip()

        if self.use_ssl:
            ctx = ssl.create_default_context()
            if not self.validate_certs:
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            client = imaplib.IMAP4_SSL(self.hostname, self.port, ssl_context=ctx, timeout=self.timeout)
        else:
            client = imaplib.IMAP4(self.hostname, self.port, timeout=self.timeout)

        if clean_user and clean_pwd:
            client.login(clean_user, clean_pwd)
        return client

    def test_connection(self, folder: str = "INBOX") -> Tuple[bool, str]:
        try:
            client = self._connect()
            try:
                res, data = client.select(folder, readonly=True)
                if res != "OK":
                    return False, f"Connected, but failed to select folder '{folder}': {data}"
                return True, f"IMAP connection and login succeeded. Folder '{folder}' is accessible."
            finally:
                try:
                    client.logout()
                except Exception:
                    pass
        except Exception as exc:
            return False, f"IMAP Connection Error ({type(exc).__name__}): {exc}"

    def fetch_recent_emails(
        self, folder: str = "INBOX", limit: int = 30, unread_only: bool = False
    ) -> Tuple[bool, list[dict[str, Any]], str]:
        try:
            client = self._connect()
            try:
                res, _ = client.select(folder, readonly=True)
                if res != "OK":
                    return False, [], f"Could not open folder '{folder}'."

                criteria = "UNSEEN" if unread_only else "ALL"
                status, search_data = client.search(None, criteria)
                if status != "OK" or not search_data or not search_data[0]:
                    return True, [], "No emails found matching criteria."

                msg_nums = search_data[0].split()
                # Take the most recent emails up to the limit
                latest_nums = msg_nums[-limit:]
                latest_nums.reverse()

                results = []
                for num in latest_nums:
                    status, msg_data = client.fetch(num, "(RFC822)")
                    if status != "OK":
                        continue
                    for response_part in msg_data:
                        if isinstance(response_part, tuple) and len(response_part) >= 2:
                            raw_email = response_part[1]
                            parsed = _parse_email_message(raw_email)
                            parsed["folder"] = folder
                            results.append(parsed)

                return True, results, f"Fetched {len(results)} email(s)."
            finally:
                try:
                    client.logout()
                except Exception:
                    pass
        except Exception as exc:
            return False, [], f"IMAP Fetch Error ({type(exc).__name__}): {exc}"


def _get_db() -> sqlite3.Connection:
    conn = sdk.database.get_connection("mail")
    conn.row_factory = sqlite3.Row
    return conn


def _init_db() -> None:
    with _get_db() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS smtp_settings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                hostname TEXT DEFAULT 'localhost',
                port INTEGER DEFAULT 25,
                use_tls INTEGER DEFAULT 0,
                start_tls INTEGER DEFAULT 0,
                username TEXT DEFAULT '',
                password TEXT DEFAULT '',
                sender_email TEXT DEFAULT 'agent@perfient.local',
                require_approval_external INTEGER DEFAULT 1,
                allowed_internal_domain TEXT DEFAULT 'perfient.local',
                imap_hostname TEXT DEFAULT '',
                imap_port INTEGER DEFAULT 993,
                imap_use_ssl INTEGER DEFAULT 1,
                imap_username TEXT DEFAULT '',
                imap_password TEXT DEFAULT '',
                imap_folder TEXT DEFAULT 'INBOX'
            )
        """)
        conn.execute("INSERT OR IGNORE INTO smtp_settings (id) VALUES (1)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS email_messages (
                id TEXT PRIMARY KEY,
                agent_id TEXT DEFAULT 'system',
                recipient TEXT NOT NULL,
                subject TEXT NOT NULL,
                body TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at REAL NOT NULL,
                sent_at REAL,
                error TEXT DEFAULT ''
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS received_emails (
                id TEXT PRIMARY KEY,
                sender TEXT NOT NULL,
                recipient TEXT DEFAULT '',
                subject TEXT NOT NULL,
                body_text TEXT NOT NULL,
                body_html TEXT DEFAULT '',
                date_str TEXT DEFAULT '',
                received_at REAL NOT NULL,
                is_read INTEGER DEFAULT 0,
                folder TEXT DEFAULT 'INBOX',
                created_at REAL NOT NULL
            )
        """)

        # Safe migration if table was already created in earlier versions
        cols = {col["name"] for col in conn.execute("PRAGMA table_info(smtp_settings)").fetchall()}
        if "imap_hostname" not in cols:
            conn.execute("ALTER TABLE smtp_settings ADD COLUMN imap_hostname TEXT DEFAULT ''")
        if "imap_port" not in cols:
            conn.execute("ALTER TABLE smtp_settings ADD COLUMN imap_port INTEGER DEFAULT 993")
        if "imap_use_ssl" not in cols:
            conn.execute("ALTER TABLE smtp_settings ADD COLUMN imap_use_ssl INTEGER DEFAULT 1")
        if "imap_username" not in cols:
            conn.execute("ALTER TABLE smtp_settings ADD COLUMN imap_username TEXT DEFAULT ''")
        if "imap_password" not in cols:
            conn.execute("ALTER TABLE smtp_settings ADD COLUMN imap_password TEXT DEFAULT ''")
        if "imap_folder" not in cols:
            conn.execute("ALTER TABLE smtp_settings ADD COLUMN imap_folder TEXT DEFAULT 'INBOX'")


_init_db()


class SendEmailRequest(BaseModel):
    recipient: str = Field(min_length=3, max_length=254)
    subject: str = Field(min_length=1, max_length=256)
    body: str = Field(min_length=1, max_length=100000)
    agent_id: Optional[str] = Field(default="agent", max_length=64)
    html: Optional[str] = Field(default=None, max_length=200000)


class MailConfigUpdate(BaseModel):
    hostname: str = Field(default="localhost", max_length=255)
    port: int = Field(default=25, ge=1, le=65535)
    use_tls: bool = Field(default=False)
    start_tls: bool = Field(default=False)
    username: str = Field(default="", max_length=255)
    password: Optional[str] = Field(default=None, max_length=255)
    sender_email: str = Field(default="agent@perfient.local", max_length=254)
    require_approval_external: bool = Field(default=True)
    allowed_internal_domain: str = Field(default="perfient.local", max_length=255)

    # Inbound IMAP Settings
    imap_hostname: str = Field(default="", max_length=255)
    imap_port: int = Field(default=993, ge=1, le=65535)
    imap_use_ssl: bool = Field(default=True)
    imap_username: str = Field(default="", max_length=255)
    imap_password: Optional[str] = Field(default=None, max_length=255)
    imap_folder: str = Field(default="INBOX", max_length=64)


def _load_sender_and_config() -> tuple[AsyncEmailSender, dict[str, Any]]:
    with _get_db() as conn:
        row = conn.execute("SELECT * FROM smtp_settings WHERE id = 1").fetchone()
    cfg = dict(row) if row else {}
    sender = AsyncEmailSender(
        hostname=cfg.get("hostname", "localhost"),
        port=int(cfg.get("port", 25)),
        use_tls=bool(cfg.get("use_tls", 0)),
        start_tls=bool(cfg.get("start_tls", 0)),
        username=cfg.get("username") or None,
        password=cfg.get("password") or None,
    )
    return sender, cfg


def _load_receiver_and_config() -> tuple[EmailReceiver, dict[str, Any]]:
    with _get_db() as conn:
        row = conn.execute("SELECT * FROM smtp_settings WHERE id = 1").fetchone()
    cfg = dict(row) if row else {}

    smtp_host = str(cfg.get("hostname", "localhost")).strip()
    imap_host = str(cfg.get("imap_hostname") or "").strip()

    # Smart fallback for IMAP host
    if not imap_host:
        if "gmail" in smtp_host.lower():
            imap_host = "imap.gmail.com"
        elif "office365" in smtp_host.lower() or "outlook" in smtp_host.lower():
            imap_host = "outlook.office365.com"
        else:
            imap_host = smtp_host or "localhost"

    imap_port = int(cfg.get("imap_port") or 993)
    imap_use_ssl = bool(cfg.get("imap_use_ssl", 1))
    imap_user = str(cfg.get("imap_username") or "").strip() or str(cfg.get("username") or "").strip()
    imap_pass = cfg.get("imap_password") or cfg.get("password") or ""

    receiver = EmailReceiver(
        hostname=imap_host,
        port=imap_port,
        use_ssl=imap_use_ssl,
        username=imap_user,
        password=imap_pass,
    )
    return receiver, cfg


def _safe_sanitize_pii(text: str) -> str:
    if hasattr(sdk, "ai") and hasattr(sdk.ai, "sanitize_pii"):
        try:
            return sdk.ai.sanitize_pii(text)
        except Exception:
            pass
    try:
        from core.sdk.ai import sanitize_pii
        return sanitize_pii(text)
    except Exception:
        return text or ""


# ============================================================================
# Outbound Endpoints (Send, Queue, Approve, Reject)
# ============================================================================

@router.post("/send")
async def send_or_queue_email(req: SendEmailRequest):
    """Dispatches email immediately or places it into the approval queue for external contacts."""
    sender, cfg = _load_sender_and_config()
    clean_body = _safe_sanitize_pii(req.body)
    msg_id = str(uuid.uuid4())
    now = time.time()

    recipient = req.recipient.strip()
    internal_domain = str(cfg.get("allowed_internal_domain", "perfient.local")).strip().lower()
    is_internal = recipient.lower().endswith(f"@{internal_domain}")
    require_approval = bool(cfg.get("require_approval_external", 1))

    if not is_internal and require_approval:
        with _get_db() as conn:
            conn.execute(
                """INSERT INTO email_messages (id, agent_id, recipient, subject, body, status, created_at)
                   VALUES (?, ?, ?, ?, ?, 'pending_approval', ?)""",
                (msg_id, req.agent_id or "agent", recipient, req.subject, clean_body, now)
            )
        return {
            "status": "pending_approval",
            "message_id": msg_id,
            "detail": f"Message queued for human approval before sending to external recipient '{recipient}'."
        }

    # Dispatch immediately (internal recipient or approval disabled)
    ok, error_detail = await sender.send_email(
        sender=str(cfg.get("sender_email", "agent@perfient.local")),
        recipients=[recipient],
        subject=req.subject,
        body_text=clean_body,
        body_html=req.html
    )

    final_status = "sent" if ok else "failed"
    with _get_db() as conn:
        conn.execute(
            """INSERT INTO email_messages (id, agent_id, recipient, subject, body, status, created_at, sent_at, error)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (msg_id, req.agent_id or "agent", recipient, req.subject, clean_body, final_status, now, now if ok else None, "" if ok else error_detail)
        )

    if not ok:
        raise HTTPException(status_code=502, detail=error_detail)

    return {"status": "sent", "message_id": msg_id}


@router.get("/queue")
def list_pending_queue():
    """List all emails pending human verification."""
    with _get_db() as conn:
        rows = conn.execute(
            "SELECT id, agent_id, recipient, subject, body, created_at FROM email_messages WHERE status = 'pending_approval' ORDER BY created_at DESC"
        ).fetchall()
        return {"queue": [dict(r) for r in rows]}


@router.post("/queue/{msg_id}/approve")
async def approve_queued_email(msg_id: str, request: Request):
    """Approve and dispatch a queued email."""
    sdk.auth.require_user(request)
    with _get_db() as conn:
        row = conn.execute("SELECT * FROM email_messages WHERE id = ? AND status = 'pending_approval'", (msg_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Queued message not found or already processed.")

    msg = dict(row)
    sender, cfg = _load_sender_and_config()
    ok, detail = await sender.send_email(
        sender=str(cfg.get("sender_email", "agent@perfient.local")),
        recipients=[msg["recipient"]],
        subject=msg["subject"],
        body_text=msg["body"]
    )

    now = time.time()
    with _get_db() as conn:
        conn.execute(
            "UPDATE email_messages SET status = ?, sent_at = ?, error = ? WHERE id = ?",
            ("sent" if ok else "failed", now if ok else None, "" if ok else detail, msg_id)
        )

    if not ok:
        raise HTTPException(status_code=502, detail=detail)

    return {"status": "approved_and_sent", "message_id": msg_id}


@router.post("/queue/{msg_id}/reject")
def reject_queued_email(msg_id: str, request: Request):
    """Reject an email from the approval queue."""
    sdk.auth.require_user(request)
    with _get_db() as conn:
        cur = conn.execute(
            "UPDATE email_messages SET status = 'rejected', error = 'Rejected by human operator' WHERE id = ? AND status = 'pending_approval'",
            (msg_id,)
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Queued message not found or already processed.")
    return {"status": "rejected", "message_id": msg_id}


@router.get("/messages")
def list_outbound_messages(limit: int = 50):
    """Retrieve audit history of dispatched or failed emails."""
    with _get_db() as conn:
        rows = conn.execute(
            "SELECT id, agent_id, recipient, subject, status, created_at, sent_at, error FROM email_messages ORDER BY created_at DESC LIMIT ?",
            (max(1, min(limit, 200)),)
        ).fetchall()
        return {"messages": [dict(r) for r in rows]}


# ============================================================================
# Inbound Endpoints (Read, Sync, View Received Emails)
# ============================================================================

@router.get("/inbox")
def list_inbox_emails(
    unread_only: bool = False,
    query: str = "",
    limit: int = Query(default=50, ge=1, le=200)
):
    """List received emails stored in local database."""
    with _get_db() as conn:
        conditions = []
        params: list[Any] = []

        if unread_only:
            conditions.append("is_read = 0")
        if query.strip():
            conditions.append("(subject LIKE ? OR sender LIKE ? OR body_text LIKE ?)")
            wildcard = f"%{query.strip()}%"
            params.extend([wildcard, wildcard, wildcard])

        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        sql = f"""
            SELECT id, sender, recipient, subject, date_str, received_at, is_read, folder,
                   substr(body_text, 1, 140) as preview
            FROM received_emails
            {where_clause}
            ORDER BY received_at DESC
            LIMIT ?
        """
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()

        unread_count = conn.execute("SELECT COUNT(*) FROM received_emails WHERE is_read = 0").fetchone()[0]
        total_count = conn.execute("SELECT COUNT(*) FROM received_emails").fetchone()[0]

        return {
            "emails": [dict(r) for r in rows],
            "unread_count": unread_count,
            "total_count": total_count,
        }


@router.get("/inbox/{msg_id}")
def get_inbox_email(msg_id: str, mark_as_read: bool = True):
    """Retrieve full content of a received email and mark it as read."""
    with _get_db() as conn:
        row = conn.execute("SELECT * FROM received_emails WHERE id = ?", (msg_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Email message not found.")

        if mark_as_read and row["is_read"] == 0:
            conn.execute("UPDATE received_emails SET is_read = 1 WHERE id = ?", (msg_id,))

        return dict(row)


@router.patch("/inbox/{msg_id}/read")
def toggle_email_read_status(msg_id: str, is_read: bool = True):
    """Mark an email as read or unread."""
    with _get_db() as conn:
        cur = conn.execute("UPDATE received_emails SET is_read = ? WHERE id = ?", (int(is_read), msg_id))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Email message not found.")
    return {"id": msg_id, "is_read": is_read}


@router.post("/sync-inbox")
async def sync_inbox_from_imap(limit: int = 30):
    """Connect to IMAP server, fetch recent incoming emails, and save new ones locally."""
    receiver, cfg = _load_receiver_and_config()
    folder = str(cfg.get("imap_folder") or "INBOX").strip() or "INBOX"

    ok, emails, detail = await asyncio.to_thread(receiver.fetch_recent_emails, folder=folder, limit=limit)
    if not ok:
        raise HTTPException(status_code=502, detail=detail)

    new_count = 0
    now = time.time()
    with _get_db() as conn:
        for m in emails:
            cur = conn.execute(
                """INSERT OR IGNORE INTO received_emails
                   (id, sender, recipient, subject, body_text, body_html, date_str, received_at, is_read, folder, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                (
                    m["id"],
                    m["sender"],
                    m["recipient"],
                    m["subject"],
                    m["body_text"],
                    m["body_html"],
                    m["date_str"],
                    m["received_at"],
                    folder,
                    now,
                )
            )
            if cur.rowcount > 0:
                new_count += 1

        unread_count = conn.execute("SELECT COUNT(*) FROM received_emails WHERE is_read = 0").fetchone()[0]
        total_count = conn.execute("SELECT COUNT(*) FROM received_emails").fetchone()[0]

    return {
        "status": "success",
        "synced_count": len(emails),
        "new_count": new_count,
        "unread_count": unread_count,
        "total_count": total_count,
        "detail": f"Inbox synchronized successfully. {new_count} new email(s) recorded."
    }


# ============================================================================
# Gateway Configuration & Connection Tests
# ============================================================================

@router.get("/settings")
def get_settings():
    """Retrieve active SMTP and IMAP settings with masked passwords."""
    with _get_db() as conn:
        row = conn.execute("SELECT * FROM smtp_settings WHERE id = 1").fetchone()
    data = dict(row) if row else {}
    data["password"] = "******" if data.get("password") else ""
    data["imap_password"] = "******" if data.get("imap_password") else ""
    return data


@router.post("/settings")
def update_settings(payload: MailConfigUpdate, request: Request):
    """Save updated SMTP and IMAP connection parameters."""
    sdk.auth.require_user(request)
    with _get_db() as conn:
        conn.execute(
            """UPDATE smtp_settings SET
               hostname = ?, port = ?, use_tls = ?, start_tls = ?,
               username = ?, sender_email = ?, require_approval_external = ?,
               allowed_internal_domain = ?,
               imap_hostname = ?, imap_port = ?, imap_use_ssl = ?,
               imap_username = ?, imap_folder = ?
               WHERE id = 1""",
            (
                payload.hostname.strip(),
                payload.port,
                int(payload.use_tls),
                int(payload.start_tls),
                payload.username.strip(),
                payload.sender_email.strip(),
                int(payload.require_approval_external),
                payload.allowed_internal_domain.strip().lower(),
                payload.imap_hostname.strip(),
                payload.imap_port,
                int(payload.imap_use_ssl),
                payload.imap_username.strip(),
                payload.imap_folder.strip() or "INBOX",
            )
        )
        if payload.password is not None and payload.password != "******":
            conn.execute("UPDATE smtp_settings SET password = ? WHERE id = 1", (payload.password.strip(),))
        if payload.imap_password is not None and payload.imap_password != "******":
            conn.execute("UPDATE smtp_settings SET imap_password = ? WHERE id = 1", (payload.imap_password.strip(),))
    return {"status": "saved"}


@router.post("/test-connection")
async def test_smtp_connection(request: Request):
    """Test outbound SMTP connectivity."""
    sdk.auth.require_user(request)
    sender, cfg = _load_sender_and_config()
    test_subject = "PerfientOS Communication Hub — Self Test"
    test_body = "This is an automated test verifying on-premise SMTP / Postfix outbound connectivity."
    sender_addr = str(cfg.get("sender_email", "agent@perfient.local"))

    ok, detail = await sender.send_email(
        sender=sender_addr,
        recipients=[sender_addr],
        subject=test_subject,
        body_text=test_body
    )
    if not ok:
        raise HTTPException(status_code=502, detail=detail)
    return {"status": "success", "detail": "Outbound SMTP test dispatched successfully."}


@router.post("/test-imap-connection")
async def test_imap_connection(request: Request):
    """Test inbound IMAP connectivity and folder access."""
    sdk.auth.require_user(request)
    receiver, cfg = _load_receiver_and_config()
    folder = str(cfg.get("imap_folder") or "INBOX").strip() or "INBOX"

    ok, detail = await asyncio.to_thread(receiver.test_connection, folder=folder)
    if not ok:
        raise HTTPException(status_code=502, detail=detail)
    return {"status": "success", "detail": detail}


# ============================================================================
# Synchronous Direct Entrypoints for LLM Agent Tools & Core OS Integration
# ============================================================================

def sync_inbox_direct(limit: int = 30) -> dict:
    """Synchronous direct entrypoint for IMAP inbox sync used by agents and tools."""
    receiver, cfg = _load_receiver_and_config()
    folder = str(cfg.get("imap_folder") or "INBOX").strip() or "INBOX"
    ok, emails, detail = receiver.fetch_recent_emails(folder=folder, limit=limit)
    if not ok:
        return {"status": "error", "error": detail, "detail": detail}

    new_count = 0
    now = time.time()
    with _get_db() as conn:
        for m in emails:
            cur = conn.execute(
                """INSERT OR IGNORE INTO received_emails
                   (id, sender, recipient, subject, body_text, body_html, date_str, received_at, is_read, folder, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                (
                    m["id"],
                    m["sender"],
                    m["recipient"],
                    m["subject"],
                    m["body_text"],
                    m["body_html"],
                    m["date_str"],
                    m["received_at"],
                    folder,
                    now,
                )
            )
            if cur.rowcount > 0:
                new_count += 1
        unread_count = conn.execute("SELECT COUNT(*) FROM received_emails WHERE is_read = 0").fetchone()[0]
        total_count = conn.execute("SELECT COUNT(*) FROM received_emails").fetchone()[0]

    return {
        "status": "success",
        "synced_count": len(emails),
        "new_count": new_count,
        "unread_count": unread_count,
        "total_count": total_count,
        "detail": f"Inbox synchronized successfully. {new_count} new email(s) recorded."
    }


def list_inbox_emails_direct(unread_only: bool = False, query: str = "", limit: int = 50) -> dict:
    """Synchronous direct entrypoint for reading inbox emails used by agents and tools."""
    return list_inbox_emails(unread_only=unread_only, query=query, limit=limit)


def get_inbox_email_direct(msg_id: str, mark_as_read: bool = True) -> dict:
    """Synchronous direct entrypoint for retrieving an email by ID used by agents and tools."""
    try:
        return get_inbox_email(msg_id=msg_id, mark_as_read=mark_as_read)
    except HTTPException as e:
        return {"error": e.detail}


def send_email_direct(recipient: str, subject: str, body: str, html: str | None = None, agent_id: str = "agent") -> dict:
    """Synchronous direct entrypoint for sending/queuing email used by agents and tools."""
    sender, cfg = _load_sender_and_config()
    clean_body = _safe_sanitize_pii(body)
    msg_id = str(uuid.uuid4())
    now = time.time()

    recip = recipient.strip()
    internal_domain = str(cfg.get("allowed_internal_domain", "perfient.local")).strip().lower()
    is_internal = recip.lower().endswith(f"@{internal_domain}")
    require_approval = bool(cfg.get("require_approval_external", 1))

    if not is_internal and require_approval:
        with _get_db() as conn:
            conn.execute(
                """INSERT INTO email_messages (id, agent_id, recipient, subject, body, status, created_at)
                   VALUES (?, ?, ?, ?, ?, 'pending_approval', ?)""",
                (msg_id, agent_id or "agent", recip, subject, clean_body, now)
            )
        return {
            "status": "pending_approval",
            "message_id": msg_id,
            "detail": f"Message queued for human approval before sending to external recipient '{recip}'."
        }

    # Dispatch via synchronous smtplib
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = str(cfg.get("sender_email", "agent@perfient.local"))
    msg["To"] = recip
    msg.set_content(clean_body)
    if html:
        msg.add_alternative(html, subtype="html")

    ok, error_detail = sender._send_sync(msg, sender=str(cfg.get("sender_email", "agent@perfient.local")), recipients=[recip])
    final_status = "sent" if ok else "failed"
    with _get_db() as conn:
        conn.execute(
            """INSERT INTO email_messages (id, agent_id, recipient, subject, body, status, created_at, sent_at, error)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (msg_id, agent_id or "agent", recip, subject, clean_body, final_status, now, now if ok else None, "" if ok else error_detail)
        )

    if not ok:
        return {"status": "failed", "error": error_detail, "message_id": msg_id}

    return {"status": "sent", "message_id": msg_id, "detail": "Email dispatched successfully."}


def list_email_messages_direct(limit: int = 50) -> dict:
    """Synchronous direct entrypoint for listing sent/queued messages used by agents and tools."""
    return list_sent_or_queued_messages(limit=limit)

