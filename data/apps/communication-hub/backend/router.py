"""
Communication Hub FastAPI Router.
Mounted dynamically at /api/communication-hub.
Supports multi-account email (SMTP / aiosmtplib & IMAP) and WhatsApp connectivity
(local private QR bridges WAHA / Evolution API & Meta WhatsApp Business Cloud API).
"""
from __future__ import annotations
import asyncio
import base64
import email
from email.header import decode_header
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parsedate_to_datetime
import hashlib
import imaplib
import json
import logging
import re
import smtplib
import ssl
import sqlite3
import time
import uuid
from typing import Any, Optional, Tuple

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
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

MASKED_SECRET = "******"
DEFAULT_WAHA_BRIDGE_URL = "http://perfient_whatsapp_bridge:3000"
_LOCAL_BRIDGE_URLS = {
    "http://host.docker.internal:3000",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://waha:3000",
    "http://perfient_whatsapp_bridge:3000",
}

EMAIL_PROVIDER_PRESETS = {
    "gmail": {
        "hostname": "smtp.gmail.com",
        "port": 587,
        "use_tls": False,
        "start_tls": True,
        "imap_hostname": "imap.gmail.com",
        "imap_port": 993,
        "imap_use_ssl": True,
    },
    "outlook": {
        "hostname": "smtp.office365.com",
        "port": 587,
        "use_tls": False,
        "start_tls": True,
        "imap_hostname": "outlook.office365.com",
        "imap_port": 993,
        "imap_use_ssl": True,
    },
    "postfix": {
        "hostname": "host.docker.internal",
        "port": 25,
        "use_tls": False,
        "start_tls": False,
        "imap_hostname": "host.docker.internal",
        "imap_port": 993,
        "imap_use_ssl": True,
    },
}


def _normalize_wa_phone(phone: str) -> str:
    """Normalize WhatsApp phone/JID into bare digits."""
    if not phone:
        return ""
    base = str(phone).split("@")[0]
    return re.sub(r"\D", "", base)


def _slugify_id(label: str, prefix: str = "acc") -> str:
    """Generate a short deterministic-style slug with random suffix."""
    slug = re.sub(r"[^a-z0-9]+", "-", (label or "").lower()).strip("-")[:24]
    suffix = uuid.uuid4().hex[:6]
    return f"{slug}-{suffix}" if slug else f"{prefix}-{suffix}"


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


def _parse_email_message(raw_bytes: bytes, account_id: str = "default") -> dict[str, Any]:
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

    unique_hash = hashlib.sha256(
        f"{account_id}_{sender}_{date_str}_{subject}".encode("utf-8")
    ).hexdigest()[:24]

    return {
        "id": unique_hash,
        "account_id": account_id,
        "sender": sender,
        "recipient": recipient,
        "subject": subject,
        "date_str": date_str,
        "received_at": received_ts,
        "body_text": text_body.strip(),
        "body_html": html_body.strip(),
    }


class AsyncEmailSender:
    """Outbound SMTP / Postfix dispatcher supporting async aiosmtplib and sync smtplib."""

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

    def _clean_credentials(self) -> tuple[str | None, str | None]:
        if not (self.username and self.password):
            return None, None
        clean_user = self.username.strip()
        clean_pwd = (
            self.password.strip().replace(" ", "")
            if "gmail" in self.hostname.lower()
            else self.password.strip()
        )
        return clean_user, clean_pwd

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

            clean_user, clean_pwd = self._clean_credentials()
            try:
                await aiosmtplib.send(
                    msg,
                    hostname=self.hostname,
                    port=self.port,
                    use_tls=is_ssl,
                    start_tls=is_starttls,
                    tls_context=tls_context,
                    username=clean_user,
                    password=clean_pwd,
                    timeout=self.timeout,
                )
                return True, "Email successfully dispatched."
            except Exception as exc:
                logger.warning("aiosmtplib dispatch failed (%s): %s", type(exc).__name__, exc)
                return False, f"SMTP Error ({type(exc).__name__}): {exc}"

        return await asyncio.to_thread(self._send_sync, msg, sender, recipients)

    def _send_sync(self, msg: EmailMessage, sender: str, recipients: list[str]) -> Tuple[bool, str]:
        try:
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

                clean_user, clean_pwd = self._clean_credentials()
                if clean_user and clean_pwd:
                    server.login(clean_user, clean_pwd)

                server.send_message(msg, from_addr=sender, to_addrs=recipients)
            return True, "Email successfully dispatched via standard smtplib."
        except Exception as exc:
            logger.warning("smtplib sync dispatch failed (%s): %s", type(exc).__name__, exc)
            return False, f"SMTP Error ({type(exc).__name__}): {exc}"


class EmailReceiver:
    """Inbound IMAP reader supporting SSL/TLS and multi-account parsing."""

    def __init__(
        self,
        hostname: str = "localhost",
        port: int = 993,
        use_ssl: bool = True,
        username: str = "",
        password: str = "",
        timeout: int = 15,
        validate_certs: bool = True,
        account_id: str = "default",
    ):
        self.hostname = hostname
        self.port = port
        self.use_ssl = use_ssl
        self.username = username
        self.password = password
        self.timeout = timeout
        self.validate_certs = validate_certs
        self.account_id = account_id

    def _connect(self) -> imaplib.IMAP4:
        clean_user = self.username.strip()
        clean_pwd = (
            self.password.strip().replace(" ", "")
            if "gmail" in self.hostname.lower()
            else self.password.strip()
        )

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
                            parsed = _parse_email_message(raw_email, account_id=self.account_id)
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


class WhatsAppClient:
    """Unified WhatsApp transport supporting WAHA, Evolution API, and Meta Cloud API."""

    def __init__(self, cfg: dict[str, Any], timeout: int = 15):
        self.mode = str(cfg.get("mode") or "waha").strip().lower()
        self.base_url = str(cfg.get("api_base_url") or DEFAULT_WAHA_BRIDGE_URL).rstrip("/")
        self.session = str(cfg.get("session_name") or "default").strip() or "default"
        self.api_key = str(cfg.get("api_key") or "").strip()
        self.phone_number_id = str(cfg.get("phone_number_id") or "").strip()
        self.access_token = str(cfg.get("access_token") or "").strip()
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.mode == "waha" and self.api_key:
            headers["X-Api-Key"] = self.api_key
        elif self.mode == "evolution" and self.api_key:
            headers["apikey"] = self.api_key
        elif self.mode == "meta_cloud" and self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        return headers

    def _send_target(self, recipient: str, body: str) -> tuple[str, dict[str, Any]]:
        digits = _normalize_wa_phone(recipient)
        if not digits:
            raise ValueError("Invalid recipient phone number.")
        if self.mode == "waha":
            return f"{self.base_url}/api/sendText", {
                "session": self.session,
                "chatId": f"{digits}@c.us",
                "text": body,
            }
        if self.mode == "evolution":
            return f"{self.base_url}/message/sendText/{self.session}", {
                "number": digits,
                "text": body,
            }
        if self.mode == "meta_cloud":
            if not self.phone_number_id or not self.access_token:
                raise ValueError("Meta Cloud API requires Phone Number ID and Access Token.")
            return f"https://graph.facebook.com/v21.0/{self.phone_number_id}/messages", {
                "messaging_product": "whatsapp",
                "to": digits,
                "type": "text",
                "text": {"body": body},
            }
        raise ValueError(f"Unsupported WhatsApp mode: {self.mode}")

    @staticmethod
    def _extract_external_id(data: Any) -> str:
        if not isinstance(data, dict):
            return ""
        if isinstance(data.get("id"), dict):
            return str(data["id"].get("id") or data["id"].get("_serialized") or "")
        if data.get("id"):
            return str(data["id"])
        if isinstance(data.get("key"), dict):
            return str(data["key"].get("id") or "")
        msgs = data.get("messages")
        if isinstance(msgs, list) and msgs and isinstance(msgs[0], dict):
            return str(msgs[0].get("id") or "")
        return ""

    @staticmethod
    def _parse_bridge_messages(raw_list: Any) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        if not isinstance(raw_list, list):
            return results
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            body = str(
                item.get("body")
                or (item.get("message") or {}).get("conversation")
                or ((item.get("message") or {}).get("extendedTextMessage") or {}).get("text")
                or item.get("text")
                or ""
            ).strip()
            if not body:
                continue
            key_obj = item.get("key") if isinstance(item.get("key"), dict) else {}
            from_me = bool(item.get("fromMe") or key_obj.get("fromMe"))
            raw_peer = (
                item.get("to") if from_me else item.get("from")
            ) or key_obj.get("remoteJid") or item.get("chatId") or ""
            peer_number = _normalize_wa_phone(str(raw_peer))
            if not peer_number:
                continue
            ext_id = ""
            if isinstance(item.get("id"), dict):
                ext_id = str(item["id"].get("_serialized") or item["id"].get("id") or "")
            else:
                ext_id = str(item.get("id") or key_obj.get("id") or "")
            ts_raw = item.get("timestamp") or item.get("messageTimestamp") or time.time()
            try:
                ts = float(ts_raw)
                if ts > 1e12:
                    ts = ts / 1000.0
            except (TypeError, ValueError):
                ts = time.time()
            results.append({
                "external_id": ext_id,
                "direction": "outbound" if from_me else "inbound",
                "peer_number": peer_number,
                "peer_name": str(item.get("pushName") or item.get("notifyName") or ""),
                "body": body,
                "timestamp": ts,
            })
        return results

    async def check_status(self) -> Tuple[bool, str, str]:
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                if self.mode == "meta_cloud":
                    if not self.phone_number_id or not self.access_token:
                        return False, "misconfigured", "Missing Phone Number ID or Access Token."
                    url = f"https://graph.facebook.com/v21.0/{self.phone_number_id}"
                    resp = await client.get(url, headers=self._headers())
                    if resp.status_code == 200:
                        d = resp.json()
                        disp = d.get("display_phone_number") or self.phone_number_id
                        return True, "connected", f"Meta Cloud API verified ({disp})."
                    return False, "error", f"Meta Graph API error ({resp.status_code}): {resp.text[:200]}"

                if self.mode == "waha":
                    url = f"{self.base_url}/api/sessions/{self.session}"
                    resp = await client.get(url, headers=self._headers())
                    if resp.status_code == 401:
                        return False, "auth_error", "WAHA rejected the API Key (HTTP 401)."
                    if resp.status_code == 404:
                        return False, "disconnected", f"WAHA session '{self.session}' not started yet."
                    if resp.status_code >= 400:
                        return False, "error", f"WAHA error ({resp.status_code}): {resp.text[:200]}"
                    state = str((resp.json() or {}).get("status") or "").upper()
                    if state == "WORKING":
                        return True, "connected", f"WAHA session '{self.session}' is WORKING."
                    if "QR" in state:
                        return False, "awaiting_qr", f"WAHA session '{self.session}' waiting for QR scan ({state})."
                    return False, state.lower() or "disconnected", f"WAHA session state: {state}"

                if self.mode == "evolution":
                    url = f"{self.base_url}/instance/connectionState/{self.session}"
                    resp = await client.get(url, headers=self._headers())
                    if resp.status_code >= 400:
                        return False, "error", f"Evolution API error ({resp.status_code}): {resp.text[:200]}"
                    data = resp.json() or {}
                    inst = data.get("instance") if isinstance(data.get("instance"), dict) else data
                    state = str(inst.get("state") or "").lower()
                    if state == "open":
                        return True, "connected", f"Evolution instance '{self.session}' is open."
                    return False, state or "disconnected", f"Evolution instance state: {state or 'unknown'}"

                return False, "error", f"Unsupported WhatsApp mode: {self.mode}"
        except Exception as exc:
            return False, "unreachable", f"WhatsApp Connection Error ({type(exc).__name__}): {exc}"

    async def get_qr_code(self) -> Tuple[bool, dict[str, Any], str]:
        if self.mode == "meta_cloud":
            return False, {}, "Meta WhatsApp Business Cloud API authenticates with Access Tokens rather than QR pairing."
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                if self.mode == "waha":
                    for start_url in (
                        f"{self.base_url}/api/sessions/start",
                        f"{self.base_url}/api/sessions/{self.session}/start",
                    ):
                        payload = {"name": self.session} if start_url.endswith("/sessions/start") else None
                        r = await client.post(start_url, headers=self._headers(), json=payload)
                        if r.status_code in (200, 201, 409, 422):
                            break

                    img_headers = {k: v for k, v in self._headers().items() if k.lower() != "content-type"}
                    img_headers["Accept"] = "image/png"
                    last_detail = ""

                    for attempt in range(8):
                        qr_resp = await client.get(
                            f"{self.base_url}/api/{self.session}/auth/qr",
                            params={"format": "image"},
                            headers=img_headers,
                        )
                        if qr_resp.status_code == 200:
                            ctype = qr_resp.headers.get("content-type", "")
                            if "image/" in ctype:
                                b64 = base64.b64encode(qr_resp.content).decode("ascii")
                                return True, {"qr_image": f"data:{ctype.split(';')[0]};base64,{b64}", "qr_text": ""}, "Scan QR in WhatsApp Linked Devices."
                            data = qr_resp.json() if qr_resp.text else {}
                            raw_val = data.get("data") or data.get("qr") or ""
                            qr_img = f"data:image/png;base64,{raw_val}" if raw_val and not str(raw_val).startswith("data:") else raw_val
                            return True, {"qr_image": qr_img, "qr_text": str(data.get("value") or "")}, "Scan QR in WhatsApp Linked Devices."

                        # Check session state while engine is booting (STARTING -> SCAN_QR_CODE / WORKING)
                        sess_resp = await client.get(
                            f"{self.base_url}/api/sessions/{self.session}",
                            headers=img_headers,
                        )
                        if sess_resp.status_code == 200:
                            state = str((sess_resp.json() or {}).get("status") or "").upper()
                            if state == "WORKING":
                                return True, {"qr_image": "", "qr_text": "", "already_connected": True}, f"WAHA session '{self.session}' is already connected (WORKING)."
                            last_detail = f"Session '{self.session}' state is {state or 'STARTING'} (HTTP {qr_resp.status_code})."
                            if state in {"STARTING", "STOPPED", ""} and attempt < 7:
                                if state == "STOPPED":
                                    await client.post(
                                        f"{self.base_url}/api/sessions/start",
                                        headers=self._headers(),
                                        json={"name": self.session},
                                    )
                                await asyncio.sleep(1.5)
                                continue

                        if qr_resp.status_code == 401:
                            return False, {"auth_error": True}, f"WAHA rejected the API Key (HTTP 401). Check Bridge API Key in account settings."
                        last_detail = f"Failed to fetch WAHA QR ({qr_resp.status_code}): {qr_resp.text[:200]}"
                        if qr_resp.status_code in (404, 422, 409) and attempt < 7:
                            await asyncio.sleep(1.5)
                            continue
                        break

                    return False, {}, last_detail or "Could not obtain QR code from WAHA."

                if self.mode == "evolution":
                    resp = await client.get(
                        f"{self.base_url}/instance/connect/{self.session}",
                        headers=self._headers(),
                    )
                    if resp.status_code >= 400:
                        return False, {}, f"Evolution QR error ({resp.status_code}): {resp.text[:200]}"
                    data = resp.json() or {}
                    b64 = data.get("base64") or ""
                    if b64 and not str(b64).startswith("data:"):
                        b64 = f"data:image/png;base64,{b64}"
                    return True, {"qr_image": b64, "qr_text": str(data.get("code") or "")}, "Scan QR in WhatsApp Linked Devices."

                return False, {}, f"QR pairing not supported for mode '{self.mode}'."
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            return False, {"connect_error": True}, f"Could not reach WhatsApp bridge at {self.base_url} ({exc})."
        except Exception as exc:
            return False, {}, f"QR Fetch Error ({type(exc).__name__}): {exc}"

    async def send_text(self, recipient: str, body: str) -> Tuple[bool, str, str]:
        try:
            url, payload = self._send_target(recipient, body)
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(url, headers=self._headers(), json=payload)
                if resp.status_code >= 400:
                    return False, "", f"WhatsApp API Error ({resp.status_code}): {resp.text[:240]}"
                data = resp.json() if resp.text else {}
                return True, self._extract_external_id(data), "WhatsApp message sent successfully."
        except Exception as exc:
            return False, "", f"WhatsApp Send Error ({type(exc).__name__}): {exc}"

    def send_text_sync(self, recipient: str, body: str) -> Tuple[bool, str, str]:
        try:
            url, payload = self._send_target(recipient, body)
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, headers=self._headers(), json=payload)
                if resp.status_code >= 400:
                    return False, "", f"WhatsApp API Error ({resp.status_code}): {resp.text[:240]}"
                data = resp.json() if resp.text else {}
                return True, self._extract_external_id(data), "WhatsApp message sent successfully."
        except Exception as exc:
            return False, "", f"WhatsApp Send Error ({type(exc).__name__}): {exc}"

    async def fetch_recent_messages(self, limit: int = 30) -> Tuple[bool, list[dict[str, Any]], str]:
        if self.mode == "meta_cloud":
            return True, [], "Meta Cloud API delivers inbound messages automatically via /api/communication-hub/whatsapp/webhook."
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                if self.mode == "waha":
                    chats_resp = await client.get(
                        f"{self.base_url}/api/{self.session}/chats",
                        headers=self._headers(),
                    )
                    if chats_resp.status_code >= 400:
                        return False, [], f"WAHA Sync Error ({chats_resp.status_code}): {chats_resp.text[:200]}"
                    chats = chats_resp.json() if chats_resp.text else []
                    collected: list[dict[str, Any]] = []
                    for chat in (chats if isinstance(chats, list) else [])[:10]:
                        chat_id = chat.get("id") or ""
                        if isinstance(chat_id, dict):
                            chat_id = chat_id.get("_serialized") or ""
                        if not chat_id:
                            continue
                        mresp = await client.get(
                            f"{self.base_url}/api/{self.session}/chats/{chat_id}/messages",
                            params={"limit": max(1, min(limit, 20))},
                            headers=self._headers(),
                        )
                        if mresp.status_code == 200:
                            collected.extend(self._parse_bridge_messages(mresp.json()))
                    return True, collected[:limit], f"Fetched {len(collected[:limit])} WhatsApp message(s)."

                if self.mode == "evolution":
                    resp = await client.post(
                        f"{self.base_url}/chat/findMessages/{self.session}",
                        headers=self._headers(),
                        json={"limit": limit},
                    )
                    if resp.status_code >= 400:
                        return False, [], f"Evolution Sync Error ({resp.status_code}): {resp.text[:200]}"
                    data = resp.json()
                    records = data.get("messages", {}).get("records", data) if isinstance(data, dict) else data
                    parsed = self._parse_bridge_messages(records)
                    return True, parsed[:limit], f"Fetched {len(parsed[:limit])} WhatsApp message(s)."

                return False, [], f"Unsupported WhatsApp mode: {self.mode}"
        except Exception as exc:
            return False, [], f"WhatsApp Sync Error ({type(exc).__name__}): {exc}"


# ============================================================================
# SQLite Storage & Schema Migration
# ============================================================================

def _get_db() -> sqlite3.Connection:
    conn = sdk.database.get_connection("mail")
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    cols = {col["name"] for col in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _init_db() -> None:
    now = time.time()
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
        for col_name, col_def in (
            ("imap_hostname", "TEXT DEFAULT ''"),
            ("imap_port", "INTEGER DEFAULT 993"),
            ("imap_use_ssl", "INTEGER DEFAULT 1"),
            ("imap_username", "TEXT DEFAULT ''"),
            ("imap_password", "TEXT DEFAULT ''"),
            ("imap_folder", "TEXT DEFAULT 'INBOX'"),
        ):
            _ensure_column(conn, "smtp_settings", col_name, col_def)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS email_accounts (
                id TEXT PRIMARY KEY,
                label TEXT NOT NULL DEFAULT 'Primary Account',
                provider TEXT DEFAULT 'custom',
                is_default INTEGER DEFAULT 0,
                enabled INTEGER DEFAULT 1,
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
                imap_folder TEXT DEFAULT 'INBOX',
                last_synced_at REAL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS email_messages (
                id TEXT PRIMARY KEY,
                account_id TEXT DEFAULT 'default',
                sender_email TEXT DEFAULT '',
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
        _ensure_column(conn, "email_messages", "account_id", "TEXT DEFAULT 'default'")
        _ensure_column(conn, "email_messages", "sender_email", "TEXT DEFAULT ''")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS received_emails (
                id TEXT PRIMARY KEY,
                account_id TEXT DEFAULT 'default',
                account_label TEXT DEFAULT '',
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
        _ensure_column(conn, "received_emails", "account_id", "TEXT DEFAULT 'default'")
        _ensure_column(conn, "received_emails", "account_label", "TEXT DEFAULT ''")

        # Auto-migrate legacy smtp_settings row into email_accounts on first upgrade
        acct_count = conn.execute("SELECT COUNT(*) FROM email_accounts").fetchone()[0]
        if acct_count == 0:
            legacy = conn.execute("SELECT * FROM smtp_settings WHERE id = 1").fetchone()
            cfg = dict(legacy) if legacy else {}
            host_lower = str(cfg.get("hostname") or "").lower()
            provider = "gmail" if "gmail" in host_lower else ("outlook" if "office365" in host_lower or "outlook" in host_lower else "custom")
            conn.execute(
                """INSERT INTO email_accounts (
                    id, label, provider, is_default, enabled,
                    hostname, port, use_tls, start_tls, username, password,
                    sender_email, require_approval_external, allowed_internal_domain,
                    imap_hostname, imap_port, imap_use_ssl, imap_username, imap_password, imap_folder,
                    created_at, updated_at
                ) VALUES (?, ?, ?, 1, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    "default",
                    cfg.get("sender_email") or "Primary Account",
                    provider,
                    cfg.get("hostname", "localhost"),
                    int(cfg.get("port", 25)),
                    int(cfg.get("use_tls", 0)),
                    int(cfg.get("start_tls", 0)),
                    cfg.get("username", ""),
                    cfg.get("password", ""),
                    cfg.get("sender_email", "agent@perfient.local"),
                    int(cfg.get("require_approval_external", 1)),
                    cfg.get("allowed_internal_domain", "perfient.local"),
                    cfg.get("imap_hostname", ""),
                    int(cfg.get("imap_port", 993)),
                    int(cfg.get("imap_use_ssl", 1)),
                    cfg.get("imap_username", ""),
                    cfg.get("imap_password", ""),
                    cfg.get("imap_folder", "INBOX"),
                    now,
                    now,
                ),
            )

        conn.execute("""
            CREATE TABLE IF NOT EXISTS whatsapp_accounts (
                id TEXT PRIMARY KEY,
                label TEXT NOT NULL DEFAULT 'WhatsApp Account',
                mode TEXT NOT NULL DEFAULT 'waha',
                is_default INTEGER DEFAULT 0,
                enabled INTEGER DEFAULT 1,
                phone_number TEXT DEFAULT '',
                api_base_url TEXT DEFAULT 'http://perfient_whatsapp_bridge:3000',
                session_name TEXT DEFAULT 'default',
                api_key TEXT DEFAULT '',
                phone_number_id TEXT DEFAULT '',
                business_account_id TEXT DEFAULT '',
                access_token TEXT DEFAULT '',
                webhook_verify_token TEXT DEFAULT '',
                require_approval INTEGER DEFAULT 1,
                trusted_numbers TEXT DEFAULT '',
                connection_status TEXT DEFAULT 'disconnected',
                last_synced_at REAL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS whatsapp_messages (
                id TEXT PRIMARY KEY,
                account_id TEXT DEFAULT '',
                account_label TEXT DEFAULT '',
                direction TEXT NOT NULL,
                peer_number TEXT NOT NULL,
                peer_name TEXT DEFAULT '',
                body TEXT NOT NULL,
                status TEXT NOT NULL,
                agent_id TEXT DEFAULT 'system',
                external_id TEXT DEFAULT '',
                is_read INTEGER DEFAULT 0,
                error TEXT DEFAULT '',
                timestamp REAL NOT NULL,
                created_at REAL NOT NULL,
                sent_at REAL
            )
        """)


_init_db()


# ============================================================================
# Pydantic Schemas
# ============================================================================

class SendEmailRequest(BaseModel):
    recipient: str = Field(min_length=3, max_length=254)
    subject: str = Field(min_length=1, max_length=256)
    body: str = Field(min_length=1, max_length=100000)
    account_id: Optional[str] = Field(default=None, max_length=64)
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
    imap_hostname: str = Field(default="", max_length=255)
    imap_port: int = Field(default=993, ge=1, le=65535)
    imap_use_ssl: bool = Field(default=True)
    imap_username: str = Field(default="", max_length=255)
    imap_password: Optional[str] = Field(default=None, max_length=255)
    imap_folder: str = Field(default="INBOX", max_length=64)


class EmailAccountPayload(MailConfigUpdate):
    label: str = Field(min_length=1, max_length=120)
    provider: str = Field(default="custom", max_length=32)
    is_default: bool = Field(default=False)
    enabled: bool = Field(default=True)


class WhatsAppAccountPayload(BaseModel):
    label: str = Field(min_length=1, max_length=120)
    mode: str = Field(default="waha", pattern="^(waha|evolution|meta_cloud)$")
    is_default: bool = Field(default=False)
    enabled: bool = Field(default=True)
    phone_number: str = Field(default="", max_length=32)
    api_base_url: str = Field(default=DEFAULT_WAHA_BRIDGE_URL, max_length=255)
    session_name: str = Field(default="default", max_length=64)
    api_key: Optional[str] = Field(default=None, max_length=255)
    phone_number_id: str = Field(default="", max_length=64)
    business_account_id: str = Field(default="", max_length=64)
    access_token: Optional[str] = Field(default=None, max_length=512)
    webhook_verify_token: Optional[str] = Field(default=None, max_length=255)
    require_approval: bool = Field(default=True)
    trusted_numbers: str = Field(default="", max_length=1000)


class SendWhatsAppRequest(BaseModel):
    recipient: str = Field(min_length=3, max_length=64)
    body: str = Field(min_length=1, max_length=16000)
    account_id: Optional[str] = Field(default=None, max_length=64)
    agent_id: Optional[str] = Field(default="agent", max_length=64)


# ============================================================================
# Account & Config Loaders
# ============================================================================

def _mask_email_account(row: dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    data["password"] = MASKED_SECRET if data.get("password") else ""
    data["imap_password"] = MASKED_SECRET if data.get("imap_password") else ""
    data["use_tls"] = bool(data.get("use_tls"))
    data["start_tls"] = bool(data.get("start_tls"))
    data["require_approval_external"] = bool(data.get("require_approval_external"))
    data["imap_use_ssl"] = bool(data.get("imap_use_ssl", 1))
    data["is_default"] = bool(data.get("is_default"))
    data["enabled"] = bool(data.get("enabled", 1))
    return data


def _mask_whatsapp_account(row: dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    data["api_key"] = MASKED_SECRET if data.get("api_key") else ""
    data["access_token"] = MASKED_SECRET if data.get("access_token") else ""
    data["webhook_verify_token"] = MASKED_SECRET if data.get("webhook_verify_token") else ""
    data["is_default"] = bool(data.get("is_default"))
    data["enabled"] = bool(data.get("enabled", 1))
    data["require_approval"] = bool(data.get("require_approval", 1))
    return data


def _get_email_account(account_id: str | None = None) -> dict[str, Any]:
    with _get_db() as conn:
        if account_id:
            row = conn.execute(
                "SELECT * FROM email_accounts WHERE id = ?", (account_id.strip(),)
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail=f"Email account '{account_id}' not found.")
            return dict(row)

        row = conn.execute(
            "SELECT * FROM email_accounts ORDER BY is_default DESC, enabled DESC, created_at ASC LIMIT 1"
        ).fetchone()
        if row:
            return dict(row)
        legacy = conn.execute("SELECT * FROM smtp_settings WHERE id = 1").fetchone()
        cfg = dict(legacy) if legacy else {}
        cfg.setdefault("id", "default")
        cfg.setdefault("label", "Primary Account")
        return cfg


def _get_whatsapp_account(account_id: str | None = None) -> dict[str, Any]:
    with _get_db() as conn:
        if account_id:
            row = conn.execute(
                "SELECT * FROM whatsapp_accounts WHERE id = ?", (account_id.strip(),)
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail=f"WhatsApp account '{account_id}' not found.")
            return dict(row)

        row = conn.execute(
            "SELECT * FROM whatsapp_accounts WHERE enabled = 1 ORDER BY is_default DESC, created_at ASC LIMIT 1"
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="No active WhatsApp account configured.")
        return dict(row)


def _load_sender_and_config(account_id: str | None = None) -> tuple[AsyncEmailSender, dict[str, Any]]:
    cfg = _get_email_account(account_id)
    sender = AsyncEmailSender(
        hostname=cfg.get("hostname", "localhost"),
        port=int(cfg.get("port", 25)),
        use_tls=bool(cfg.get("use_tls", 0)),
        start_tls=bool(cfg.get("start_tls", 0)),
        username=cfg.get("username") or None,
        password=cfg.get("password") or None,
    )
    return sender, cfg


def _load_receiver_and_config(account_id: str | None = None) -> tuple[EmailReceiver, dict[str, Any]]:
    cfg = _get_email_account(account_id)
    smtp_host = str(cfg.get("hostname", "localhost")).strip()
    imap_host = str(cfg.get("imap_hostname") or "").strip()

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
        account_id=str(cfg.get("id") or "default"),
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


def _store_received_emails(account_id: str, account_label: str, folder: str, emails: list[dict[str, Any]]) -> dict[str, int]:
    new_count = 0
    now = time.time()
    with _get_db() as conn:
        for m in emails:
            cur = conn.execute(
                """INSERT OR IGNORE INTO received_emails
                   (id, account_id, account_label, sender, recipient, subject, body_text, body_html, date_str, received_at, is_read, folder, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                (
                    m["id"],
                    account_id,
                    account_label,
                    m["sender"],
                    m["recipient"],
                    m["subject"],
                    m["body_text"],
                    m["body_html"],
                    m["date_str"],
                    m["received_at"],
                    folder,
                    now,
                ),
            )
            if cur.rowcount > 0:
                new_count += 1
        conn.execute("UPDATE email_accounts SET last_synced_at = ? WHERE id = ?", (now, account_id))
        unread_count = conn.execute("SELECT COUNT(*) FROM received_emails WHERE is_read = 0").fetchone()[0]
        total_count = conn.execute("SELECT COUNT(*) FROM received_emails").fetchone()[0]
    return {"new_count": new_count, "unread_count": unread_count, "total_count": total_count}


def _sync_single_email_account_sync(account_id: str, limit: int = 30) -> Tuple[bool, dict[str, Any]]:
    receiver, cfg = _load_receiver_and_config(account_id)
    folder = str(cfg.get("imap_folder") or "INBOX").strip() or "INBOX"
    ok, emails, detail = receiver.fetch_recent_emails(folder=folder, limit=limit)
    if not ok:
        return False, {"status": "error", "account_id": account_id, "detail": detail, "error": detail}
    counts = _store_received_emails(account_id, str(cfg.get("label") or account_id), folder, emails)
    return True, {
        "status": "success",
        "account_id": account_id,
        "account_label": cfg.get("label") or account_id,
        "synced_count": len(emails),
        "new_count": counts["new_count"],
        "unread_count": counts["unread_count"],
        "total_count": counts["total_count"],
        "detail": f"Synced '{cfg.get('label') or account_id}': {counts['new_count']} new email(s).",
    }


async def _sync_single_email_account_async(account_id: str, limit: int = 30) -> Tuple[bool, dict[str, Any]]:
    receiver, cfg = _load_receiver_and_config(account_id)
    folder = str(cfg.get("imap_folder") or "INBOX").strip() or "INBOX"
    ok, emails, detail = await asyncio.to_thread(receiver.fetch_recent_emails, folder=folder, limit=limit)
    if not ok:
        return False, {"status": "error", "account_id": account_id, "detail": detail, "error": detail}
    counts = _store_received_emails(account_id, str(cfg.get("label") or account_id), folder, emails)
    return True, {
        "status": "success",
        "account_id": account_id,
        "account_label": cfg.get("label") or account_id,
        "synced_count": len(emails),
        "new_count": counts["new_count"],
        "unread_count": counts["unread_count"],
        "total_count": counts["total_count"],
        "detail": f"Synced '{cfg.get('label') or account_id}': {counts['new_count']} new email(s).",
    }


def _sync_legacy_smtp_settings(conn: sqlite3.Connection, acct: dict[str, Any]) -> None:
    conn.execute(
        """UPDATE smtp_settings SET
           hostname = ?, port = ?, use_tls = ?, start_tls = ?,
           username = ?, password = ?, sender_email = ?, require_approval_external = ?,
           allowed_internal_domain = ?,
           imap_hostname = ?, imap_port = ?, imap_use_ssl = ?,
           imap_username = ?, imap_password = ?, imap_folder = ?
           WHERE id = 1""",
        (
            acct.get("hostname", "localhost"),
            int(acct.get("port", 25)),
            int(bool(acct.get("use_tls", 0))),
            int(bool(acct.get("start_tls", 0))),
            acct.get("username", ""),
            acct.get("password", ""),
            acct.get("sender_email", "agent@perfient.local"),
            int(bool(acct.get("require_approval_external", 1))),
            acct.get("allowed_internal_domain", "perfient.local"),
            acct.get("imap_hostname", ""),
            int(acct.get("imap_port", 993)),
            int(bool(acct.get("imap_use_ssl", 1))),
            acct.get("imap_username", ""),
            acct.get("imap_password", ""),
            acct.get("imap_folder", "INBOX"),
        ),
    )


# ============================================================================
# Multi-Account Email Management Endpoints
# ============================================================================

@router.get("/accounts")
def list_email_accounts():
    """List all configured email accounts with unread counts and masked secrets."""
    with _get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM email_accounts ORDER BY is_default DESC, created_at ASC"
        ).fetchall()
        counts = dict(
            conn.execute(
                "SELECT account_id, COUNT(*) FROM received_emails WHERE is_read = 0 GROUP BY account_id"
            ).fetchall()
        )
    accounts = []
    for row in rows:
        item = _mask_email_account(dict(row))
        item["unread_count"] = counts.get(item["id"], 0)
        accounts.append(item)
    return {"accounts": accounts}


@router.post("/accounts")
def create_email_account(payload: EmailAccountPayload, request: Request):
    """Create a new email account configuration (SMTP + IMAP)."""
    sdk.auth.require_user(request)
    acct_id = _slugify_id(payload.label or payload.sender_email, prefix="mail")
    now = time.time()
    smtp_pwd = "" if payload.password in (None, MASKED_SECRET) else payload.password.strip()
    imap_pwd = "" if payload.imap_password in (None, MASKED_SECRET) else payload.imap_password.strip()

    with _get_db() as conn:
        existing_count = conn.execute("SELECT COUNT(*) FROM email_accounts").fetchone()[0]
        is_def = 1 if (payload.is_default or existing_count == 0) else 0
        if is_def:
            conn.execute("UPDATE email_accounts SET is_default = 0")

        conn.execute(
            """INSERT INTO email_accounts (
                id, label, provider, is_default, enabled,
                hostname, port, use_tls, start_tls, username, password,
                sender_email, require_approval_external, allowed_internal_domain,
                imap_hostname, imap_port, imap_use_ssl, imap_username, imap_password, imap_folder,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                acct_id,
                payload.label.strip(),
                payload.provider.strip().lower() or "custom",
                is_def,
                int(payload.enabled),
                payload.hostname.strip(),
                payload.port,
                int(payload.use_tls),
                int(payload.start_tls),
                payload.username.strip(),
                smtp_pwd,
                payload.sender_email.strip(),
                int(payload.require_approval_external),
                payload.allowed_internal_domain.strip().lower(),
                payload.imap_hostname.strip(),
                payload.imap_port,
                int(payload.imap_use_ssl),
                payload.imap_username.strip(),
                imap_pwd,
                payload.imap_folder.strip() or "INBOX",
                now,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM email_accounts WHERE id = ?", (acct_id,)).fetchone()
        if is_def and row:
            _sync_legacy_smtp_settings(conn, dict(row))

    return {"status": "created", "account": _mask_email_account(dict(row))}


@router.put("/accounts/{account_id}")
def update_email_account(account_id: str, payload: EmailAccountPayload, request: Request):
    """Update an existing email account, preserving saved passwords when masked."""
    sdk.auth.require_user(request)
    now = time.time()
    with _get_db() as conn:
        existing = conn.execute("SELECT * FROM email_accounts WHERE id = ?", (account_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Email account not found.")

        is_def = 1 if payload.is_default else int(existing["is_default"])
        if payload.is_default:
            conn.execute("UPDATE email_accounts SET is_default = 0")

        conn.execute(
            """UPDATE email_accounts SET
               label = ?, provider = ?, is_default = ?, enabled = ?,
               hostname = ?, port = ?, use_tls = ?, start_tls = ?,
               username = ?, sender_email = ?, require_approval_external = ?,
               allowed_internal_domain = ?,
               imap_hostname = ?, imap_port = ?, imap_use_ssl = ?,
               imap_username = ?, imap_folder = ?, updated_at = ?
               WHERE id = ?""",
            (
                payload.label.strip(),
                payload.provider.strip().lower() or "custom",
                is_def,
                int(payload.enabled),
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
                now,
                account_id,
            ),
        )
        if payload.password is not None and payload.password != MASKED_SECRET:
            conn.execute("UPDATE email_accounts SET password = ? WHERE id = ?", (payload.password.strip(), account_id))
        if payload.imap_password is not None and payload.imap_password != MASKED_SECRET:
            conn.execute("UPDATE email_accounts SET imap_password = ? WHERE id = ?", (payload.imap_password.strip(), account_id))

        row = conn.execute("SELECT * FROM email_accounts WHERE id = ?", (account_id,)).fetchone()
        if is_def and row:
            _sync_legacy_smtp_settings(conn, dict(row))

    return {"status": "updated", "account": _mask_email_account(dict(row))}


@router.delete("/accounts/{account_id}")
def delete_email_account(account_id: str, request: Request):
    """Remove an email account and promote another account to default if needed."""
    sdk.auth.require_user(request)
    with _get_db() as conn:
        existing = conn.execute("SELECT is_default FROM email_accounts WHERE id = ?", (account_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Email account not found.")
        total = conn.execute("SELECT COUNT(*) FROM email_accounts").fetchone()[0]
        if total <= 1:
            raise HTTPException(status_code=400, detail="At least one email account must remain configured.")

        conn.execute("DELETE FROM email_accounts WHERE id = ?", (account_id,))
        if existing["is_default"]:
            nxt = conn.execute("SELECT * FROM email_accounts ORDER BY created_at ASC LIMIT 1").fetchone()
            if nxt:
                conn.execute("UPDATE email_accounts SET is_default = 1 WHERE id = ?", (nxt["id"],))
                _sync_legacy_smtp_settings(conn, dict(nxt))
    return {"status": "deleted", "account_id": account_id}


@router.post("/accounts/{account_id}/set-default")
def set_default_email_account(account_id: str, request: Request):
    """Set the specified email account as default for outgoing agent dispatches."""
    sdk.auth.require_user(request)
    with _get_db() as conn:
        row = conn.execute("SELECT * FROM email_accounts WHERE id = ?", (account_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Email account not found.")
        conn.execute("UPDATE email_accounts SET is_default = 0")
        conn.execute("UPDATE email_accounts SET is_default = 1 WHERE id = ?", (account_id,))
        updated = conn.execute("SELECT * FROM email_accounts WHERE id = ?", (account_id,)).fetchone()
        if updated:
            _sync_legacy_smtp_settings(conn, dict(updated))
    return {"status": "updated", "default_account_id": account_id}


@router.post("/accounts/{account_id}/test-smtp")
async def test_email_account_smtp(account_id: str, request: Request):
    """Test outbound SMTP connectivity for a specific account."""
    sdk.auth.require_user(request)
    sender, cfg = _load_sender_and_config(account_id)
    sender_addr = str(cfg.get("sender_email", "agent@perfient.local"))
    ok, detail = await sender.send_email(
        sender=sender_addr,
        recipients=[sender_addr],
        subject=f"PerfientOS Communication Hub — Test ({cfg.get('label', account_id)})",
        body_text="Automated test verifying outbound SMTP connectivity.",
    )
    if not ok:
        raise HTTPException(status_code=502, detail=detail)
    return {"status": "success", "detail": f"SMTP test dispatched via {sender_addr}."}


@router.post("/accounts/{account_id}/test-imap")
async def test_email_account_imap(account_id: str, request: Request):
    """Test inbound IMAP connectivity for a specific account."""
    sdk.auth.require_user(request)
    receiver, cfg = _load_receiver_and_config(account_id)
    folder = str(cfg.get("imap_folder") or "INBOX").strip() or "INBOX"
    ok, detail = await asyncio.to_thread(receiver.test_connection, folder=folder)
    if not ok:
        raise HTTPException(status_code=502, detail=detail)
    return {"status": "success", "detail": detail}


@router.post("/accounts/{account_id}/sync")
async def sync_single_account_inbox(account_id: str, limit: int = 30):
    """Sync inbound IMAP emails for a single configured account."""
    ok, res = await _sync_single_email_account_async(account_id, limit=limit)
    if not ok:
        raise HTTPException(status_code=502, detail=res.get("detail", "IMAP sync failed."))
    return res


# ============================================================================
# Outbound Email Endpoints (Send, Queue, Approve, Reject)
# ============================================================================

@router.post("/send")
async def send_or_queue_email(req: SendEmailRequest):
    """Dispatches email immediately or places it into the approval queue for external contacts."""
    sender, cfg = _load_sender_and_config(req.account_id)
    account_id = str(cfg.get("id") or "default")
    sender_email = str(cfg.get("sender_email") or "agent@perfient.local")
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
                """INSERT INTO email_messages
                   (id, account_id, sender_email, agent_id, recipient, subject, body, status, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'pending_approval', ?)""",
                (msg_id, account_id, sender_email, req.agent_id or "agent", recipient, req.subject, clean_body, now),
            )
        return {
            "status": "pending_approval",
            "message_id": msg_id,
            "account_id": account_id,
            "detail": f"Message queued for human approval before sending from '{sender_email}' to external recipient '{recipient}'.",
        }

    ok, error_detail = await sender.send_email(
        sender=sender_email,
        recipients=[recipient],
        subject=req.subject,
        body_text=clean_body,
        body_html=req.html,
    )

    final_status = "sent" if ok else "failed"
    with _get_db() as conn:
        conn.execute(
            """INSERT INTO email_messages
               (id, account_id, sender_email, agent_id, recipient, subject, body, status, created_at, sent_at, error)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                msg_id,
                account_id,
                sender_email,
                req.agent_id or "agent",
                recipient,
                req.subject,
                clean_body,
                final_status,
                now,
                now if ok else None,
                "" if ok else error_detail,
            ),
        )

    if not ok:
        raise HTTPException(status_code=502, detail=error_detail)

    return {"status": "sent", "message_id": msg_id, "account_id": account_id}


@router.get("/queue")
def list_pending_queue(account_id: Optional[str] = None):
    """List all emails pending human verification."""
    with _get_db() as conn:
        params: list[Any] = []
        acct_filter = ""
        if account_id and account_id != "all":
            acct_filter = "AND m.account_id = ?"
            params.append(account_id)
        rows = conn.execute(
            f"""SELECT m.id, m.account_id, m.sender_email,
                       COALESCE(a.label, m.account_id) AS account_label,
                       m.agent_id, m.recipient, m.subject, m.body, m.created_at
                FROM email_messages m
                LEFT JOIN email_accounts a ON m.account_id = a.id
                WHERE m.status = 'pending_approval' {acct_filter}
                ORDER BY m.created_at DESC""",
            params,
        ).fetchall()
        return {"queue": [dict(r) for r in rows]}


@router.post("/queue/{msg_id}/approve")
async def approve_queued_email(msg_id: str, request: Request):
    """Approve and dispatch a queued email using its assigned account."""
    sdk.auth.require_user(request)
    with _get_db() as conn:
        row = conn.execute(
            "SELECT * FROM email_messages WHERE id = ? AND status = 'pending_approval'", (msg_id,)
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Queued message not found or already processed.")

    msg = dict(row)
    sender, cfg = _load_sender_and_config(msg.get("account_id"))
    ok, detail = await sender.send_email(
        sender=str(cfg.get("sender_email", "agent@perfient.local")),
        recipients=[msg["recipient"]],
        subject=msg["subject"],
        body_text=msg["body"],
    )

    now = time.time()
    with _get_db() as conn:
        conn.execute(
            "UPDATE email_messages SET status = ?, sent_at = ?, error = ? WHERE id = ?",
            ("sent" if ok else "failed", now if ok else None, "" if ok else detail, msg_id),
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
            (msg_id,),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Queued message not found or already processed.")
    return {"status": "rejected", "message_id": msg_id}


@router.get("/messages")
def list_outbound_messages(account_id: Optional[str] = None, limit: int = 50):
    """Retrieve audit history of dispatched or failed emails."""
    with _get_db() as conn:
        params: list[Any] = []
        where_clause = ""
        if account_id and account_id != "all":
            where_clause = "WHERE m.account_id = ?"
            params.append(account_id)
        params.append(max(1, min(limit, 200)))
        rows = conn.execute(
            f"""SELECT m.id, m.account_id, m.sender_email,
                       COALESCE(a.label, m.account_id) AS account_label,
                       m.agent_id, m.recipient, m.subject, m.status, m.created_at, m.sent_at, m.error
                FROM email_messages m
                LEFT JOIN email_accounts a ON m.account_id = a.id
                {where_clause}
                ORDER BY m.created_at DESC LIMIT ?""",
            params,
        ).fetchall()
        return {"messages": [dict(r) for r in rows]}


# ============================================================================
# Inbound Email Endpoints (Read, Sync, View Received Emails)
# ============================================================================

@router.get("/inbox")
def list_inbox_emails(
    unread_only: bool = False,
    query: str = "",
    account_id: Optional[str] = None,
    limit: int = Query(default=50, ge=1, le=200),
):
    """List received emails stored in local database, optionally filtered by account."""
    with _get_db() as conn:
        conditions = []
        params: list[Any] = []

        if account_id and account_id != "all":
            conditions.append("r.account_id = ?")
            params.append(account_id)
        if unread_only:
            conditions.append("r.is_read = 0")
        if query.strip():
            conditions.append("(r.subject LIKE ? OR r.sender LIKE ? OR r.body_text LIKE ?)")
            wildcard = f"%{query.strip()}%"
            params.extend([wildcard, wildcard, wildcard])

        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        sql = f"""
            SELECT r.id, r.account_id,
                   COALESCE(NULLIF(r.account_label, ''), a.label, r.account_id) AS account_label,
                   r.sender, r.recipient, r.subject, r.date_str, r.received_at, r.is_read, r.folder,
                   substr(r.body_text, 1, 140) as preview
            FROM received_emails r
            LEFT JOIN email_accounts a ON r.account_id = a.id
            {where_clause}
            ORDER BY r.received_at DESC
            LIMIT ?
        """
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()

        if account_id and account_id != "all":
            unread_count = conn.execute(
                "SELECT COUNT(*) FROM received_emails WHERE is_read = 0 AND account_id = ?", (account_id,)
            ).fetchone()[0]
            total_count = conn.execute(
                "SELECT COUNT(*) FROM received_emails WHERE account_id = ?", (account_id,)
            ).fetchone()[0]
        else:
            unread_count = conn.execute("SELECT COUNT(*) FROM received_emails WHERE is_read = 0").fetchone()[0]
            total_count = conn.execute("SELECT COUNT(*) FROM received_emails").fetchone()[0]
        total_unread_count = conn.execute("SELECT COUNT(*) FROM received_emails WHERE is_read = 0").fetchone()[0]

        return {
            "emails": [dict(r) for r in rows],
            "unread_count": unread_count,
            "total_count": total_count,
            "total_unread_count": total_unread_count,
        }


@router.get("/inbox/{msg_id}")
def get_inbox_email(msg_id: str, mark_as_read: bool = True):
    """Retrieve full content of a received email and mark it as read."""
    with _get_db() as conn:
        row = conn.execute(
            """SELECT r.*, COALESCE(NULLIF(r.account_label, ''), a.label, r.account_id) AS account_label
               FROM received_emails r
               LEFT JOIN email_accounts a ON r.account_id = a.id
               WHERE r.id = ?""",
            (msg_id,),
        ).fetchone()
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
async def sync_inbox_from_imap(account_id: Optional[str] = None, limit: int = 30):
    """Connect to IMAP server(s), fetch recent incoming emails, and archive locally."""
    if account_id and account_id != "all":
        return await sync_single_account_inbox(account_id, limit=limit)

    with _get_db() as conn:
        acct_rows = conn.execute(
            "SELECT id, label FROM email_accounts WHERE enabled = 1 ORDER BY is_default DESC, created_at ASC"
        ).fetchall()

    if not acct_rows:
        return await sync_single_account_inbox("default", limit=limit)

    total_synced = 0
    total_new = 0
    errors: list[str] = []
    for acct in acct_rows:
        ok, res = await _sync_single_email_account_async(acct["id"], limit=limit)
        if ok:
            total_synced += res["synced_count"]
            total_new += res["new_count"]
        else:
            errors.append(f"{acct['label']}: {res.get('detail', 'sync failed')}")

    with _get_db() as conn:
        unread_count = conn.execute("SELECT COUNT(*) FROM received_emails WHERE is_read = 0").fetchone()[0]
        total_count = conn.execute("SELECT COUNT(*) FROM received_emails").fetchone()[0]

    if errors and total_synced == 0 and len(errors) == len(acct_rows):
        raise HTTPException(status_code=502, detail="; ".join(errors))

    summary = f"Synced {len(acct_rows)} account(s). {total_new} new email(s) recorded."
    if errors:
        summary += f" Warnings: {'; '.join(errors)}"
    return {
        "status": "success",
        "synced_count": total_synced,
        "new_count": total_new,
        "unread_count": unread_count,
        "total_count": total_count,
        "errors": errors,
        "detail": summary,
    }


# ============================================================================
# Backward-Compatible Gateway Settings & Tests
# ============================================================================

@router.get("/settings")
def get_settings(account_id: Optional[str] = None):
    """Retrieve active SMTP and IMAP settings for the default or specified account."""
    acct = _get_email_account(account_id)
    return _mask_email_account(acct)


@router.post("/settings")
def update_settings(payload: MailConfigUpdate, request: Request, account_id: Optional[str] = None):
    """Save updated SMTP and IMAP connection parameters onto default or target account."""
    sdk.auth.require_user(request)
    target = _get_email_account(account_id)
    target_id = str(target.get("id") or "default")
    now = time.time()

    with _get_db() as conn:
        conn.execute(
            """UPDATE email_accounts SET
               hostname = ?, port = ?, use_tls = ?, start_tls = ?,
               username = ?, sender_email = ?, require_approval_external = ?,
               allowed_internal_domain = ?,
               imap_hostname = ?, imap_port = ?, imap_use_ssl = ?,
               imap_username = ?, imap_folder = ?, updated_at = ?
               WHERE id = ?""",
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
                now,
                target_id,
            ),
        )
        if payload.password is not None and payload.password != MASKED_SECRET:
            conn.execute("UPDATE email_accounts SET password = ? WHERE id = ?", (payload.password.strip(), target_id))
        if payload.imap_password is not None and payload.imap_password != MASKED_SECRET:
            conn.execute("UPDATE email_accounts SET imap_password = ? WHERE id = ?", (payload.imap_password.strip(), target_id))

        updated = conn.execute("SELECT * FROM email_accounts WHERE id = ?", (target_id,)).fetchone()
        if updated and updated["is_default"]:
            _sync_legacy_smtp_settings(conn, dict(updated))
    return {"status": "saved", "account_id": target_id}


@router.post("/test-connection")
async def test_smtp_connection(request: Request, account_id: Optional[str] = None):
    """Test outbound SMTP connectivity."""
    sdk.auth.require_user(request)
    acct = _get_email_account(account_id)
    return await test_email_account_smtp(str(acct.get("id") or "default"), request)


@router.post("/test-imap-connection")
async def test_imap_connection(request: Request, account_id: Optional[str] = None):
    """Test inbound IMAP connectivity and folder access."""
    sdk.auth.require_user(request)
    acct = _get_email_account(account_id)
    return await test_email_account_imap(str(acct.get("id") or "default"), request)


# ============================================================================
# WhatsApp Account Management & Messaging Endpoints
# ============================================================================

@router.get("/whatsapp/accounts")
def list_whatsapp_accounts():
    """List configured WhatsApp accounts with unread/pending counts and masked credentials."""
    with _get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM whatsapp_accounts ORDER BY is_default DESC, created_at ASC"
        ).fetchall()
        unread_map = dict(
            conn.execute(
                "SELECT account_id, COUNT(*) FROM whatsapp_messages WHERE direction = 'inbound' AND is_read = 0 GROUP BY account_id"
            ).fetchall()
        )
        pending_map = dict(
            conn.execute(
                "SELECT account_id, COUNT(*) FROM whatsapp_messages WHERE status = 'pending_approval' GROUP BY account_id"
            ).fetchall()
        )
    accounts = []
    for row in rows:
        item = _mask_whatsapp_account(dict(row))
        item["unread_count"] = unread_map.get(item["id"], 0)
        item["pending_count"] = pending_map.get(item["id"], 0)
        accounts.append(item)
    return {"accounts": accounts}


@router.post("/whatsapp/accounts")
def create_whatsapp_account(payload: WhatsAppAccountPayload, request: Request):
    """Register a new WhatsApp account (WAHA, Evolution API, or Meta Cloud API)."""
    sdk.auth.require_user(request)
    acct_id = _slugify_id(payload.label or payload.phone_number or "whatsapp", prefix="wa")
    now = time.time()

    api_key = "" if payload.api_key in (None, MASKED_SECRET) else payload.api_key.strip()
    access_token = "" if payload.access_token in (None, MASKED_SECRET) else payload.access_token.strip()
    verify_token = (
        uuid.uuid4().hex[:16]
        if payload.mode == "meta_cloud" and not payload.webhook_verify_token
        else ("" if payload.webhook_verify_token in (None, MASKED_SECRET) else payload.webhook_verify_token.strip())
    )

    with _get_db() as conn:
        count = conn.execute("SELECT COUNT(*) FROM whatsapp_accounts").fetchone()[0]
        existing_waha_count = conn.execute("SELECT COUNT(*) FROM whatsapp_accounts WHERE mode = 'waha'").fetchone()[0]
        is_def = 1 if (payload.is_default or count == 0) else 0
        if is_def:
            conn.execute("UPDATE whatsapp_accounts SET is_default = 0")

        req_url = payload.api_base_url.strip() or DEFAULT_WAHA_BRIDGE_URL
        final_session = payload.session_name.strip() or "default"
        if payload.mode == "waha" and (
            not payload.api_base_url.strip()
            or (req_url.rstrip("/") == DEFAULT_WAHA_BRIDGE_URL and existing_waha_count >= 1)
        ):
            _, _, req_url = _managed_bridge_names_for_id(acct_id, use_primary=(existing_waha_count == 0))
            final_session = "default"

        conn.execute(
            """INSERT INTO whatsapp_accounts (
                id, label, mode, is_default, enabled, phone_number,
                api_base_url, session_name, api_key,
                phone_number_id, business_account_id, access_token, webhook_verify_token,
                require_approval, trusted_numbers, connection_status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'configured', ?, ?)""",
            (
                acct_id,
                payload.label.strip(),
                payload.mode,
                is_def,
                int(payload.enabled),
                _normalize_wa_phone(payload.phone_number) or payload.phone_number.strip(),
                req_url,
                final_session,
                api_key,
                payload.phone_number_id.strip(),
                payload.business_account_id.strip(),
                access_token,
                verify_token,
                int(payload.require_approval),
                payload.trusted_numbers.strip(),
                now,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM whatsapp_accounts WHERE id = ?", (acct_id,)).fetchone()
    return {"status": "created", "account": _mask_whatsapp_account(dict(row))}


@router.put("/whatsapp/accounts/{account_id}")
def update_whatsapp_account(account_id: str, payload: WhatsAppAccountPayload, request: Request):
    """Update a WhatsApp account while preserving masked tokens/keys."""
    sdk.auth.require_user(request)
    now = time.time()
    with _get_db() as conn:
        existing = conn.execute("SELECT * FROM whatsapp_accounts WHERE id = ?", (account_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="WhatsApp account not found.")

        is_def = 1 if payload.is_default else int(existing["is_default"])
        if payload.is_default:
            conn.execute("UPDATE whatsapp_accounts SET is_default = 0")

        conn.execute(
            """UPDATE whatsapp_accounts SET
               label = ?, mode = ?, is_default = ?, enabled = ?, phone_number = ?,
               api_base_url = ?, session_name = ?,
               phone_number_id = ?, business_account_id = ?,
               require_approval = ?, trusted_numbers = ?, updated_at = ?
               WHERE id = ?""",
            (
                payload.label.strip(),
                payload.mode,
                is_def,
                int(payload.enabled),
                _normalize_wa_phone(payload.phone_number) or payload.phone_number.strip(),
                payload.api_base_url.strip() or DEFAULT_WAHA_BRIDGE_URL,
                payload.session_name.strip() or "default",
                payload.phone_number_id.strip(),
                payload.business_account_id.strip(),
                int(payload.require_approval),
                payload.trusted_numbers.strip(),
                now,
                account_id,
            ),
        )
        if payload.api_key is not None and payload.api_key != MASKED_SECRET:
            conn.execute("UPDATE whatsapp_accounts SET api_key = ? WHERE id = ?", (payload.api_key.strip(), account_id))
        if payload.access_token is not None and payload.access_token != MASKED_SECRET:
            conn.execute("UPDATE whatsapp_accounts SET access_token = ? WHERE id = ?", (payload.access_token.strip(), account_id))
        if payload.webhook_verify_token is not None and payload.webhook_verify_token != MASKED_SECRET:
            conn.execute("UPDATE whatsapp_accounts SET webhook_verify_token = ? WHERE id = ?", (payload.webhook_verify_token.strip(), account_id))

        row = conn.execute("SELECT * FROM whatsapp_accounts WHERE id = ?", (account_id,)).fetchone()
    return {"status": "updated", "account": _mask_whatsapp_account(dict(row))}


@router.delete("/whatsapp/accounts/{account_id}")
def delete_whatsapp_account(account_id: str, request: Request):
    """Delete a WhatsApp account, remove any dedicated bridge container, and promote a fallback default."""
    sdk.auth.require_user(request)
    dedicated_container = ""
    with _get_db() as conn:
        existing = conn.execute(
            "SELECT is_default, api_base_url FROM whatsapp_accounts WHERE id = ?", (account_id,)
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="WhatsApp account not found.")
        m = re.fullmatch(r"http://(perfient-waha-[a-z0-9-]+):3000", str(existing["api_base_url"] or "").strip().lower())
        if m:
            dedicated_container = m.group(1)
        conn.execute("DELETE FROM whatsapp_accounts WHERE id = ?", (account_id,))
        if existing["is_default"]:
            nxt = conn.execute("SELECT id FROM whatsapp_accounts ORDER BY created_at ASC LIMIT 1").fetchone()
            if nxt:
                conn.execute("UPDATE whatsapp_accounts SET is_default = 1 WHERE id = ?", (nxt["id"],))
    if dedicated_container:
        try:
            from core.apps.whatsapp_bridge import remove_waha_bridge
            remove_waha_bridge(dedicated_container)
        except Exception:
            pass
    return {"status": "deleted", "account_id": account_id}


@router.post("/whatsapp/accounts/{account_id}/set-default")
def set_default_whatsapp_account(account_id: str, request: Request):
    """Mark one WhatsApp account as the default account for outgoing agent messages."""
    sdk.auth.require_user(request)
    with _get_db() as conn:
        row = conn.execute("SELECT id FROM whatsapp_accounts WHERE id = ?", (account_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="WhatsApp account not found.")
        conn.execute("UPDATE whatsapp_accounts SET is_default = 0")
        conn.execute("UPDATE whatsapp_accounts SET is_default = 1 WHERE id = ?", (account_id,))
    return {"status": "updated", "default_account_id": account_id}


def _managed_bridge_names_for_id(account_id: str | None = None, use_primary: bool = False) -> tuple[str, str, str]:
    try:
        from core.apps.whatsapp_bridge import managed_bridge_names
        return managed_bridge_names(account_id, use_primary=use_primary)
    except Exception:
        if use_primary or not account_id:
            return "perfient_whatsapp_bridge", "perfient-waha-sessions", DEFAULT_WAHA_BRIDGE_URL
        safe = re.sub(r"[^a-z0-9]+", "-", str(account_id).lower()).strip("-")[:32] or "acct"
        cname = f"perfient-waha-{safe}"
        return cname, f"perfient-waha-sessions-{safe}", f"http://{cname}:3000"


def _ensure_managed_waha_bridge(
    container_name: str | None = None, volume_name: str | None = None
) -> dict[str, Any]:
    try:
        from core.apps.whatsapp_bridge import ensure_waha_bridge
        if container_name:
            return ensure_waha_bridge(container_name=container_name, volume_name=volume_name)
        return ensure_waha_bridge()
    except Exception as exc:
        return {"ok": False, "detail": f"Managed WhatsApp bridge helper unavailable: {exc}"}


def _call_ensure_waha_bridge(container_name: str | None = None, volume_name: str | None = None) -> dict[str, Any]:
    """Call _ensure_managed_waha_bridge while staying compatible with zero-arg test mocks."""
    if container_name is None and volume_name is None:
        return _ensure_managed_waha_bridge()
    try:
        return _ensure_managed_waha_bridge(container_name=container_name, volume_name=volume_name)
    except TypeError:
        return _ensure_managed_waha_bridge()


def _managed_waha_bridge_status(container_name: str | None = None) -> dict[str, Any]:
    try:
        from core.apps.whatsapp_bridge import get_waha_bridge_status
        if container_name:
            return get_waha_bridge_status(container_name=container_name)
        return get_waha_bridge_status()
    except Exception as exc:
        return {"available": False, "running": False, "ready": False, "detail": str(exc)}


def _is_local_bridge_url(url: str | None) -> bool:
    clean = (url or "").strip().rstrip("/").lower()
    if clean in _LOCAL_BRIDGE_URLS:
        return True
    if re.fullmatch(r"http://perfient[-_]waha[-_a-z0-9]*:3000", clean):
        return True
    return bool(re.fullmatch(r"http://(?:172\.\d+|10\.\d+|192\.168)\.\d+\.\d+:3000", clean))


def _managed_bridge_target_for_account(cfg: dict[str, Any]) -> tuple[str, str]:
    """Resolve dedicated (container_name, volume_name) for a local WAHA account."""
    acct_id = str(cfg.get("id") or "")
    clean_url = str(cfg.get("api_base_url") or "").strip().rstrip("/").lower()
    m = re.fullmatch(r"http://(perfient[-_]waha[-_a-z0-9]*):3000", clean_url)
    if m:
        cname = m.group(1)
        vol = "perfient-waha-sessions" if cname == "perfient_whatsapp_bridge" else f"{cname}-sessions"
        return cname, vol

    with _get_db() as conn:
        other_primary = conn.execute(
            """SELECT id FROM whatsapp_accounts
               WHERE mode = 'waha' AND id != ?
               AND (api_base_url LIKE '%perfient_whatsapp_bridge%' OR created_at < ?)
               LIMIT 1""",
            (acct_id, float(cfg.get("created_at") or time.time())),
        ).fetchone()

    if not other_primary:
        return "perfient_whatsapp_bridge", "perfient-waha-sessions"
    cname, vol, _ = _managed_bridge_names_for_id(acct_id, use_primary=False)
    return cname, vol


def _bind_account_to_managed_bridge(account_id: str, bridge_res: dict[str, Any]) -> None:
    new_url = str(bridge_res.get("url") or DEFAULT_WAHA_BRIDGE_URL).strip()
    new_key = str(bridge_res.get("api_key") or "").strip()
    with _get_db() as conn:
        if new_key:
            conn.execute(
                "UPDATE whatsapp_accounts SET api_base_url = ?, api_key = ?, updated_at = ? WHERE id = ?",
                (new_url, new_key, time.time(), account_id),
            )
        else:
            conn.execute(
                "UPDATE whatsapp_accounts SET api_base_url = ?, updated_at = ? WHERE id = ?",
                (new_url, time.time(), account_id),
            )


@router.get("/whatsapp/bridge/status")
async def get_whatsapp_bridge_status(request: Request, account_id: Optional[str] = None):
    """Return status of the built-in managed WAHA Docker container (primary or per-account)."""
    sdk.auth.require_user(request)
    cname = None
    if account_id:
        cfg = _get_whatsapp_account(account_id)
        cname, _ = _managed_bridge_target_for_account(cfg)
    return await asyncio.to_thread(_managed_waha_bridge_status, cname)


@router.post("/whatsapp/bridge/start")
async def start_whatsapp_bridge(request: Request, account_id: Optional[str] = None):
    """Start or provision built-in local WAHA Docker container(s) and bind local accounts."""
    sdk.auth.require_user(request)
    if account_id:
        cfg = _get_whatsapp_account(account_id)
        cname, vol = _managed_bridge_target_for_account(cfg)
        res = await asyncio.to_thread(_call_ensure_waha_bridge, cname, vol)
        if not res.get("ok"):
            raise HTTPException(status_code=502, detail=res.get("detail") or "Failed to start built-in WAHA bridge.")
        _bind_account_to_managed_bridge(account_id, res)
        return {"status": "success", **res}

    with _get_db() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM whatsapp_accounts WHERE mode = 'waha' AND enabled = 1 ORDER BY created_at ASC"
            ).fetchall()
        ]
    local_rows = [r for r in rows if _is_local_bridge_url(r.get("api_base_url"))]
    if not local_rows:
        res = await asyncio.to_thread(_call_ensure_waha_bridge)
        if not res.get("ok"):
            raise HTTPException(status_code=502, detail=res.get("detail") or "Failed to start built-in WAHA bridge.")
        return {"status": "success", **res}

    results = []
    errors = []
    provisioned: dict[tuple[str, str], dict[str, Any]] = {}
    for r in local_rows:
        target = _managed_bridge_target_for_account(r)
        if target not in provisioned:
            bridge_res = await asyncio.to_thread(_call_ensure_waha_bridge, target[0], target[1])
            provisioned[target] = bridge_res
        else:
            bridge_res = provisioned[target]
        if bridge_res.get("ok"):
            _bind_account_to_managed_bridge(r["id"], bridge_res)
            results.append(bridge_res)
        else:
            errors.append(f"{r['label']}: {bridge_res.get('detail', 'failed')}")

    if not results and errors:
        raise HTTPException(status_code=502, detail="; ".join(errors))
    primary_res = dict(results[0])
    if len(results) > 1 or errors:
        summary = f"Started {len(results)} managed WAHA bridge(s)."
        if errors:
            summary += f" Errors: {'; '.join(errors)}"
        primary_res["detail"] = summary
    return {"status": "success", **primary_res, "bridges": results}


@router.get("/whatsapp/accounts/{account_id}/status")
@router.post("/whatsapp/accounts/{account_id}/test")
async def test_whatsapp_account(account_id: str, request: Request):
    """Probe connection status of a WhatsApp bridge or Cloud API account."""
    sdk.auth.require_user(request)
    cfg = _get_whatsapp_account(account_id)
    ok, state_label, detail = await WhatsAppClient(cfg).check_status()

    if state_label in {"unreachable", "auth_error"} and cfg.get("mode") == "waha" and _is_local_bridge_url(cfg.get("api_base_url")):
        cname, vol = _managed_bridge_target_for_account(cfg)
        bridge_res = await asyncio.to_thread(_call_ensure_waha_bridge, cname, vol)
        if bridge_res.get("ok"):
            _bind_account_to_managed_bridge(account_id, bridge_res)
            cfg = _get_whatsapp_account(account_id)
            ok, state_label, detail = await WhatsAppClient(cfg).check_status()
        else:
            detail = f"{detail} | {bridge_res.get('detail', '')}"

    with _get_db() as conn:
        conn.execute(
            "UPDATE whatsapp_accounts SET connection_status = ?, updated_at = ? WHERE id = ?",
            (state_label, time.time(), account_id),
        )
    if not ok and state_label in {"error", "unreachable", "auth_error", "misconfigured"}:
        raise HTTPException(status_code=502, detail=detail)
    return {"status": "success" if ok else "pending", "connection_status": state_label, "detail": detail}


@router.post("/whatsapp/accounts/{account_id}/qr")
async def fetch_whatsapp_qr(account_id: str, request: Request):
    """Fetch a pairing QR code from a self-hosted WAHA or Evolution WhatsApp bridge."""
    sdk.auth.require_user(request)
    cfg = _get_whatsapp_account(account_id)
    ok, qr_payload, detail = await WhatsAppClient(cfg).get_qr_code()

    if not ok and cfg.get("mode") == "waha" and (qr_payload.get("connect_error") or qr_payload.get("auth_error")) and _is_local_bridge_url(cfg.get("api_base_url")):
        cname, vol = _managed_bridge_target_for_account(cfg)
        bridge_res = await asyncio.to_thread(_call_ensure_waha_bridge, cname, vol)
        if bridge_res.get("ok"):
            _bind_account_to_managed_bridge(account_id, bridge_res)
            cfg = _get_whatsapp_account(account_id)
            ok, qr_payload, detail = await WhatsAppClient(cfg).get_qr_code()
        else:
            detail = f"{detail} Built-in WAHA bridge could not auto-start: {bridge_res.get('detail', '')}"

    if ok and qr_payload.get("already_connected"):
        with _get_db() as conn:
            conn.execute(
                "UPDATE whatsapp_accounts SET connection_status = 'connected', updated_at = ? WHERE id = ?",
                (time.time(), account_id),
            )
    elif not ok:
        if qr_payload.get("connect_error"):
            detail = (
                f"{detail} Click 'Start Built-in Bridge' in the QR modal, or if running a manual WAHA container "
                "on port 3000 pass `-e WHATSAPP_API_KEY=<key>` and set Bridge URL to http://host.docker.internal:3000."
            )
        raise HTTPException(status_code=502, detail=detail)

    return {"status": "success", "detail": detail, **qr_payload}


def _whatsapp_approval_needed(cfg: dict[str, Any], recipient_digits: str) -> bool:
    if not bool(cfg.get("require_approval", 1)):
        return False
    trusted_raw = str(cfg.get("trusted_numbers") or "")
    trusted_set = {_normalize_wa_phone(n) for n in trusted_raw.split(",") if _normalize_wa_phone(n)}
    return recipient_digits not in trusted_set


@router.post("/whatsapp/send")
async def send_or_queue_whatsapp(req: SendWhatsAppRequest):
    """Send a WhatsApp text message or place it into human approval queue."""
    cfg = _get_whatsapp_account(req.account_id)
    account_id = str(cfg["id"])
    account_label = str(cfg.get("label") or account_id)
    recipient_digits = _normalize_wa_phone(req.recipient)
    if not recipient_digits:
        raise HTTPException(status_code=400, detail="Valid recipient phone number is required.")

    clean_body = _safe_sanitize_pii(req.body)
    msg_id = str(uuid.uuid4())
    now = time.time()

    if _whatsapp_approval_needed(cfg, recipient_digits):
        with _get_db() as conn:
            conn.execute(
                """INSERT INTO whatsapp_messages
                   (id, account_id, account_label, direction, peer_number, body, status, agent_id, is_read, timestamp, created_at)
                   VALUES (?, ?, ?, 'outbound', ?, ?, 'pending_approval', ?, 1, ?, ?)""",
                (msg_id, account_id, account_label, recipient_digits, clean_body, req.agent_id or "agent", now, now),
            )
        return {
            "status": "pending_approval",
            "message_id": msg_id,
            "account_id": account_id,
            "detail": f"WhatsApp message queued for human approval before sending to '{recipient_digits}'.",
        }

    client = WhatsAppClient(cfg)
    ok, ext_id, detail = await client.send_text(recipient_digits, clean_body)
    final_status = "sent" if ok else "failed"
    with _get_db() as conn:
        conn.execute(
            """INSERT INTO whatsapp_messages
               (id, account_id, account_label, direction, peer_number, body, status, agent_id, external_id, is_read, error, timestamp, created_at, sent_at)
               VALUES (?, ?, ?, 'outbound', ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)""",
            (
                msg_id,
                account_id,
                account_label,
                recipient_digits,
                clean_body,
                final_status,
                req.agent_id or "agent",
                ext_id,
                "" if ok else detail,
                now,
                now,
                now if ok else None,
            ),
        )
    if not ok:
        raise HTTPException(status_code=502, detail=detail)
    return {"status": "sent", "message_id": msg_id, "external_id": ext_id, "account_id": account_id}


@router.get("/whatsapp/queue")
def list_whatsapp_queue(account_id: Optional[str] = None):
    """List outbound WhatsApp messages awaiting human verification."""
    with _get_db() as conn:
        params: list[Any] = []
        acct_filter = ""
        if account_id and account_id != "all":
            acct_filter = "AND m.account_id = ?"
            params.append(account_id)
        rows = conn.execute(
            f"""SELECT m.*, COALESCE(NULLIF(m.account_label, ''), a.label, m.account_id) AS account_label
                FROM whatsapp_messages m
                LEFT JOIN whatsapp_accounts a ON m.account_id = a.id
                WHERE m.status = 'pending_approval' {acct_filter}
                ORDER BY m.created_at DESC""",
            params,
        ).fetchall()
    return {"queue": [dict(r) for r in rows]}


@router.post("/whatsapp/queue/{msg_id}/approve")
async def approve_queued_whatsapp(msg_id: str, request: Request):
    """Approve and dispatch a queued WhatsApp message."""
    sdk.auth.require_user(request)
    with _get_db() as conn:
        row = conn.execute(
            "SELECT * FROM whatsapp_messages WHERE id = ? AND status = 'pending_approval'", (msg_id,)
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Queued WhatsApp message not found or already processed.")

    msg = dict(row)
    cfg = _get_whatsapp_account(msg.get("account_id"))
    client = WhatsAppClient(cfg)
    ok, ext_id, detail = await client.send_text(msg["peer_number"], msg["body"])
    now = time.time()
    with _get_db() as conn:
        conn.execute(
            "UPDATE whatsapp_messages SET status = ?, external_id = ?, sent_at = ?, error = ? WHERE id = ?",
            ("sent" if ok else "failed", ext_id, now if ok else None, "" if ok else detail, msg_id),
        )
    if not ok:
        raise HTTPException(status_code=502, detail=detail)
    return {"status": "approved_and_sent", "message_id": msg_id, "external_id": ext_id}


@router.post("/whatsapp/queue/{msg_id}/reject")
def reject_queued_whatsapp(msg_id: str, request: Request):
    """Reject a queued WhatsApp message."""
    sdk.auth.require_user(request)
    with _get_db() as conn:
        cur = conn.execute(
            "UPDATE whatsapp_messages SET status = 'rejected', error = 'Rejected by human operator' WHERE id = ? AND status = 'pending_approval'",
            (msg_id,),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Queued WhatsApp message not found or already processed.")
    return {"status": "rejected", "message_id": msg_id}


@router.get("/whatsapp/messages")
def list_whatsapp_messages(
    account_id: Optional[str] = None,
    direction: Optional[str] = None,
    peer_number: str = "",
    unread_only: bool = False,
    query: str = "",
    limit: int = Query(default=50, ge=1, le=200),
):
    """List WhatsApp messages (inbound + outbound), with optional filters."""
    with _get_db() as conn:
        conditions = []
        params: list[Any] = []
        if account_id and account_id != "all":
            conditions.append("m.account_id = ?")
            params.append(account_id)
        if direction in {"inbound", "outbound"}:
            conditions.append("m.direction = ?")
            params.append(direction)
        if peer_number.strip():
            conditions.append("m.peer_number LIKE ?")
            params.append(f"%{_normalize_wa_phone(peer_number) or peer_number.strip()}%")
        if unread_only:
            conditions.append("m.direction = 'inbound' AND m.is_read = 0")
        if query.strip():
            conditions.append("(m.body LIKE ? OR m.peer_number LIKE ? OR m.peer_name LIKE ?)")
            wc = f"%{query.strip()}%"
            params.extend([wc, wc, wc])

        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        params.append(limit)
        rows = conn.execute(
            f"""SELECT m.*, COALESCE(NULLIF(m.account_label, ''), a.label, m.account_id) AS account_label
                FROM whatsapp_messages m
                LEFT JOIN whatsapp_accounts a ON m.account_id = a.id
                {where_clause}
                ORDER BY m.timestamp DESC
                LIMIT ?""",
            params,
        ).fetchall()

        unread_count = conn.execute(
            "SELECT COUNT(*) FROM whatsapp_messages WHERE direction = 'inbound' AND is_read = 0"
        ).fetchone()[0]
        pending_count = conn.execute(
            "SELECT COUNT(*) FROM whatsapp_messages WHERE status = 'pending_approval'"
        ).fetchone()[0]

    return {
        "messages": [dict(r) for r in rows],
        "unread_count": unread_count,
        "pending_count": pending_count,
    }


@router.patch("/whatsapp/messages/{msg_id}/read")
def mark_whatsapp_message_read(msg_id: str, is_read: bool = True):
    """Mark a WhatsApp message as read or unread."""
    with _get_db() as conn:
        cur = conn.execute("UPDATE whatsapp_messages SET is_read = ? WHERE id = ?", (int(is_read), msg_id))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="WhatsApp message not found.")
    return {"id": msg_id, "is_read": is_read}


def _store_whatsapp_messages(account_id: str, account_label: str, items: list[dict[str, Any]]) -> int:
    now = time.time()
    new_count = 0
    with _get_db() as conn:
        for item in items:
            ext_id = str(item.get("external_id") or "").strip()
            if ext_id:
                dup = conn.execute(
                    "SELECT id FROM whatsapp_messages WHERE account_id = ? AND external_id = ?",
                    (account_id, ext_id),
                ).fetchone()
                if dup:
                    continue
            direction = item.get("direction") or "inbound"
            status = "received" if direction == "inbound" else "sent"
            is_read = 0 if direction == "inbound" else 1
            msg_id = str(uuid.uuid4())
            conn.execute(
                """INSERT INTO whatsapp_messages
                   (id, account_id, account_label, direction, peer_number, peer_name, body, status, agent_id, external_id, is_read, timestamp, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'whatsapp-sync', ?, ?, ?, ?)""",
                (
                    msg_id,
                    account_id,
                    account_label,
                    direction,
                    item["peer_number"],
                    item.get("peer_name") or "",
                    item["body"],
                    status,
                    ext_id,
                    is_read,
                    float(item.get("timestamp") or now),
                    now,
                ),
            )
            new_count += 1
        conn.execute("UPDATE whatsapp_accounts SET last_synced_at = ? WHERE id = ?", (now, account_id))
    return new_count


@router.post("/whatsapp/sync")
async def sync_whatsapp_messages(account_id: Optional[str] = None, limit: int = 30):
    """Fetch recent messages from configured WhatsApp bridge account(s)."""
    if account_id and account_id != "all":
        cfg = _get_whatsapp_account(account_id)
        accts = [cfg]
    else:
        with _get_db() as conn:
            rows = conn.execute("SELECT * FROM whatsapp_accounts WHERE enabled = 1").fetchall()
        if not rows:
            raise HTTPException(status_code=404, detail="No active WhatsApp account configured.")
        accts = [dict(r) for r in rows]

    total_new = 0
    details = []
    errors = []
    for cfg in accts:
        client = WhatsAppClient(cfg)
        ok, msgs, detail = await client.fetch_recent_messages(limit=limit)
        if not ok:
            errors.append(f"{cfg['label']}: {detail}")
            continue
        new_cnt = _store_whatsapp_messages(cfg["id"], cfg.get("label") or cfg["id"], msgs)
        total_new += new_cnt
        details.append(detail)

    if errors and not details:
        raise HTTPException(status_code=502, detail="; ".join(errors))

    return {
        "status": "success",
        "new_count": total_new,
        "errors": errors,
        "detail": "; ".join(details) if details else f"Synced {total_new} new WhatsApp message(s).",
    }


def _extract_inbound_webhook_events(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Parse inbound message events across Meta Cloud API, WAHA, and Evolution formats."""
    events: list[dict[str, Any]] = []

    # 1. Meta WhatsApp Business Cloud API format
    if payload.get("object") == "whatsapp_business_account" or "entry" in payload:
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                val = change.get("value") or {}
                meta_info = val.get("metadata") or {}
                phone_number_id = str(meta_info.get("phone_number_id") or "")
                contacts = {
                    str(c.get("wa_id") or ""): (c.get("profile") or {}).get("name", "")
                    for c in (val.get("contacts") or [])
                    if isinstance(c, dict)
                }
                for m in val.get("messages") or []:
                    if not isinstance(m, dict):
                        continue
                    peer = _normalize_wa_phone(str(m.get("from") or ""))
                    text_body = str((m.get("text") or {}).get("body") or m.get("caption") or "").strip()
                    if not text_body:
                        mtype = m.get("type") or "attachment"
                        text_body = f"[{mtype} message]"
                    try:
                        ts = float(m.get("timestamp") or time.time())
                    except (TypeError, ValueError):
                        ts = time.time()
                    events.append({
                        "account_match_phone_id": phone_number_id,
                        "external_id": str(m.get("id") or ""),
                        "peer_number": peer,
                        "peer_name": contacts.get(peer, ""),
                        "body": text_body,
                        "direction": "inbound",
                        "timestamp": ts,
                    })
        return events

    # 2. WAHA webhook format
    if "payload" in payload and isinstance(payload.get("payload"), dict):
        p = payload["payload"]
        from_me = bool(p.get("fromMe"))
        if not from_me and p.get("body"):
            ext_id = p.get("id", {}).get("_serialized") if isinstance(p.get("id"), dict) else str(p.get("id") or "")
            events.append({
                "account_match_session": str(payload.get("session") or ""),
                "external_id": ext_id or "",
                "peer_number": _normalize_wa_phone(str(p.get("from") or "")),
                "peer_name": str((p.get("_data") or {}).get("notifyName") or ""),
                "body": str(p.get("body") or ""),
                "direction": "inbound",
                "timestamp": float(p.get("timestamp") or time.time()),
            })
        return events

    # 3. Evolution API webhook format
    if "data" in payload and isinstance(payload.get("data"), dict):
        d = payload["data"]
        key = d.get("key") or {}
        if not key.get("fromMe"):
            msg_obj = d.get("message") or {}
            text_body = str(
                msg_obj.get("conversation")
                or (msg_obj.get("extendedTextMessage") or {}).get("text")
                or ""
            ).strip()
            if text_body:
                events.append({
                    "account_match_session": str(payload.get("instance") or ""),
                    "external_id": str(key.get("id") or ""),
                    "peer_number": _normalize_wa_phone(str(key.get("remoteJid") or "")),
                    "peer_name": str(d.get("pushName") or ""),
                    "body": text_body,
                    "direction": "inbound",
                    "timestamp": float(d.get("messageTimestamp") or time.time()),
                })
    return events


@router.get("/whatsapp/webhook")
def verify_whatsapp_webhook(request: Request):
    """Verify Meta WhatsApp Business Cloud API webhook challenge subscription."""
    params = request.query_params
    mode = params.get("hub.mode", "")
    token = params.get("hub.verify_token", "")
    challenge = params.get("hub.challenge", "")

    if mode != "subscribe" or not token:
        raise HTTPException(status_code=403, detail="Invalid webhook verification mode or missing token.")

    with _get_db() as conn:
        row = conn.execute(
            "SELECT id FROM whatsapp_accounts WHERE webhook_verify_token = ? AND webhook_verify_token != ''",
            (token,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=403, detail="Webhook verify token mismatch.")

    return PlainTextResponse(content=challenge, status_code=200)


@router.post("/whatsapp/webhook")
async def receive_whatsapp_webhook(request: Request):
    """Ingest inbound WhatsApp webhook events from Meta Cloud API, WAHA, or Evolution API."""
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON webhook payload.")

    events = _extract_inbound_webhook_events(payload if isinstance(payload, dict) else {})
    if not events:
        return {"status": "ignored", "recorded": 0}

    recorded = 0
    with _get_db() as conn:
        default_acct = conn.execute(
            "SELECT * FROM whatsapp_accounts ORDER BY is_default DESC, created_at ASC LIMIT 1"
        ).fetchone()

        for ev in events:
            acct = None
            if ev.get("account_match_phone_id"):
                acct = conn.execute(
                    "SELECT * FROM whatsapp_accounts WHERE phone_number_id = ?",
                    (ev["account_match_phone_id"],),
                ).fetchone()
            elif ev.get("account_match_session"):
                acct = conn.execute(
                    "SELECT * FROM whatsapp_accounts WHERE session_name = ?",
                    (ev["account_match_session"],),
                ).fetchone()
            acct = acct or default_acct
            acct_id = str(acct["id"]) if acct else "default-whatsapp"
            acct_label = str(acct["label"]) if acct else "WhatsApp"

            recorded += _store_whatsapp_messages(acct_id, acct_label, [ev])

    return {"status": "received", "recorded": recorded}


# ============================================================================
# Synchronous Direct Entrypoints for LLM Agent Tools & Core OS Integration
# ============================================================================

def list_email_accounts_direct() -> dict:
    """List configured email accounts for agent selection."""
    return list_email_accounts()


def sync_inbox_direct(limit: int = 30, account_id: str | None = None) -> dict:
    """Synchronous direct entrypoint for IMAP inbox sync used by agents and tools."""
    if account_id and account_id != "all":
        ok, res = _sync_single_email_account_sync(account_id, limit=limit)
        return res

    with _get_db() as conn:
        acct_rows = conn.execute(
            "SELECT id, label FROM email_accounts WHERE enabled = 1 ORDER BY is_default DESC, created_at ASC"
        ).fetchall()
    if not acct_rows:
        _, res = _sync_single_email_account_sync("default", limit=limit)
        return res

    total_synced = 0
    total_new = 0
    errors = []
    for acct in acct_rows:
        ok, res = _sync_single_email_account_sync(acct["id"], limit=limit)
        if ok:
            total_synced += res["synced_count"]
            total_new += res["new_count"]
        else:
            errors.append(f"{acct['label']}: {res.get('detail', 'failed')}")

    with _get_db() as conn:
        unread_count = conn.execute("SELECT COUNT(*) FROM received_emails WHERE is_read = 0").fetchone()[0]
        total_count = conn.execute("SELECT COUNT(*) FROM received_emails").fetchone()[0]

    if errors and total_synced == 0:
        return {"status": "error", "error": "; ".join(errors), "detail": "; ".join(errors)}

    return {
        "status": "success",
        "synced_count": total_synced,
        "new_count": total_new,
        "unread_count": unread_count,
        "total_count": total_count,
        "detail": f"Inbox synchronized across {len(acct_rows)} account(s). {total_new} new email(s) recorded.",
    }


def list_inbox_emails_direct(
    unread_only: bool = False,
    query: str = "",
    limit: int = 50,
    account_id: str | None = None,
) -> dict:
    """Synchronous direct entrypoint for reading inbox emails used by agents and tools."""
    return list_inbox_emails(unread_only=unread_only, query=query, account_id=account_id, limit=limit)


def read_inbox_emails_full_direct(
    unread_only: bool = False,
    query: str = "",
    limit: int = 30,
    account_id: str | None = None,
    max_body_chars: int = 2000,
) -> dict:
    """Read inbox emails including truncated body_text without mutating is_read."""
    safe_limit = max(1, min(int(limit or 30), 200))
    safe_body_chars = max(100, min(int(max_body_chars or 2000), 20000))
    with _get_db() as conn:
        conditions = []
        params: list[Any] = []

        if account_id and account_id != "all":
            conditions.append("r.account_id = ?")
            params.append(account_id)
        if unread_only:
            conditions.append("r.is_read = 0")
        if query and query.strip():
            conditions.append("(r.subject LIKE ? OR r.sender LIKE ? OR r.body_text LIKE ?)")
            wildcard = f"%{query.strip()}%"
            params.extend([wildcard, wildcard, wildcard])

        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        sql = f"""
            SELECT r.id, r.account_id,
                   COALESCE(NULLIF(r.account_label, ''), a.label, r.account_id) AS account_label,
                   r.sender, r.recipient, r.subject, r.date_str, r.received_at, r.is_read, r.folder,
                   r.body_text
            FROM received_emails r
            LEFT JOIN email_accounts a ON r.account_id = a.id
            {where_clause}
            ORDER BY r.received_at DESC
            LIMIT ?
        """
        params.append(safe_limit)
        rows = conn.execute(sql, params).fetchall()

        if account_id and account_id != "all":
            unread_count = conn.execute(
                "SELECT COUNT(*) FROM received_emails WHERE is_read = 0 AND account_id = ?", (account_id,)
            ).fetchone()[0]
            total_count = conn.execute(
                "SELECT COUNT(*) FROM received_emails WHERE account_id = ?", (account_id,)
            ).fetchone()[0]
        else:
            unread_count = conn.execute("SELECT COUNT(*) FROM received_emails WHERE is_read = 0").fetchone()[0]
            total_count = conn.execute("SELECT COUNT(*) FROM received_emails").fetchone()[0]

    emails = []
    for row in rows:
        item = dict(row)
        body = str(item.get("body_text") or "")
        item["body_text"] = body[:safe_body_chars]
        item["preview"] = body[:140]
        emails.append(item)

    return {
        "emails": emails,
        "unread_count": unread_count,
        "total_count": total_count,
    }


def get_inbox_email_direct(msg_id: str, mark_as_read: bool = True) -> dict:
    """Synchronous direct entrypoint for retrieving an email by ID used by agents and tools."""
    try:
        return get_inbox_email(msg_id=msg_id, mark_as_read=mark_as_read)
    except HTTPException as e:
        return {"error": e.detail}


def send_email_direct(
    recipient: str,
    subject: str,
    body: str,
    html: str | None = None,
    agent_id: str = "agent",
    account_id: str | None = None,
) -> dict:
    """Synchronous direct entrypoint for sending/queuing email used by agents and tools."""
    try:
        sender, cfg = _load_sender_and_config(account_id)
    except HTTPException as e:
        return {"status": "failed", "error": e.detail}

    acct_id = str(cfg.get("id") or "default")
    sender_email = str(cfg.get("sender_email") or "agent@perfient.local")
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
                """INSERT INTO email_messages
                   (id, account_id, sender_email, agent_id, recipient, subject, body, status, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'pending_approval', ?)""",
                (msg_id, acct_id, sender_email, agent_id or "agent", recip, subject, clean_body, now),
            )
        return {
            "status": "pending_approval",
            "message_id": msg_id,
            "account_id": acct_id,
            "detail": f"Message queued for human approval before sending from '{sender_email}' to external recipient '{recip}'.",
        }

    msg = sender._build_message(sender_email, [recip], subject, clean_body, html)
    ok, error_detail = sender._send_sync(msg, sender=sender_email, recipients=[recip])
    final_status = "sent" if ok else "failed"
    with _get_db() as conn:
        conn.execute(
            """INSERT INTO email_messages
               (id, account_id, sender_email, agent_id, recipient, subject, body, status, created_at, sent_at, error)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                msg_id,
                acct_id,
                sender_email,
                agent_id or "agent",
                recip,
                subject,
                clean_body,
                final_status,
                now,
                now if ok else None,
                "" if ok else error_detail,
            ),
        )

    if not ok:
        return {"status": "failed", "error": error_detail, "message_id": msg_id}

    return {"status": "sent", "message_id": msg_id, "account_id": acct_id, "detail": "Email dispatched successfully."}


def list_email_messages_direct(limit: int = 50, account_id: str | None = None) -> dict:
    """Synchronous direct entrypoint for listing sent/queued messages used by agents and tools."""
    return list_outbound_messages(account_id=account_id, limit=limit)


def list_whatsapp_accounts_direct() -> dict:
    """Synchronous direct entrypoint listing configured WhatsApp accounts."""
    return list_whatsapp_accounts()


def read_whatsapp_messages_direct(
    unread_only: bool = False,
    query: str = "",
    limit: int = 50,
    account_id: str | None = None,
    peer_number: str = "",
) -> dict:
    """Synchronous direct entrypoint for reading archived WhatsApp messages."""
    return list_whatsapp_messages(
        account_id=account_id,
        peer_number=peer_number,
        unread_only=unread_only,
        query=query,
        limit=limit,
    )


def send_whatsapp_direct(
    recipient: str,
    body: str,
    account_id: str | None = None,
    agent_id: str = "agent",
) -> dict:
    """Synchronous direct entrypoint for sending or queuing a WhatsApp message."""
    try:
        cfg = _get_whatsapp_account(account_id)
    except HTTPException as e:
        return {"status": "failed", "error": e.detail}

    acct_id = str(cfg["id"])
    acct_label = str(cfg.get("label") or acct_id)
    recipient_digits = _normalize_wa_phone(recipient)
    if not recipient_digits:
        return {"status": "failed", "error": "Invalid recipient phone number."}

    clean_body = _safe_sanitize_pii(body)
    msg_id = str(uuid.uuid4())
    now = time.time()

    if _whatsapp_approval_needed(cfg, recipient_digits):
        with _get_db() as conn:
            conn.execute(
                """INSERT INTO whatsapp_messages
                   (id, account_id, account_label, direction, peer_number, body, status, agent_id, is_read, timestamp, created_at)
                   VALUES (?, ?, ?, 'outbound', ?, ?, 'pending_approval', ?, 1, ?, ?)""",
                (msg_id, acct_id, acct_label, recipient_digits, clean_body, agent_id or "agent", now, now),
            )
        return {
            "status": "pending_approval",
            "message_id": msg_id,
            "account_id": acct_id,
            "detail": f"WhatsApp message queued for human approval before sending to '{recipient_digits}'.",
        }

    client = WhatsAppClient(cfg)
    ok, ext_id, detail = client.send_text_sync(recipient_digits, clean_body)
    final_status = "sent" if ok else "failed"
    with _get_db() as conn:
        conn.execute(
            """INSERT INTO whatsapp_messages
               (id, account_id, account_label, direction, peer_number, body, status, agent_id, external_id, is_read, error, timestamp, created_at, sent_at)
               VALUES (?, ?, ?, 'outbound', ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)""",
            (
                msg_id,
                acct_id,
                acct_label,
                recipient_digits,
                clean_body,
                final_status,
                agent_id or "agent",
                ext_id,
                "" if ok else detail,
                now,
                now,
                now if ok else None,
            ),
        )
    if not ok:
        return {"status": "failed", "error": detail, "message_id": msg_id}
    return {"status": "sent", "message_id": msg_id, "external_id": ext_id, "account_id": acct_id}


def sync_whatsapp_direct(limit: int = 30, account_id: str | None = None) -> dict:
    """Synchronous direct entrypoint to fetch recent WhatsApp messages via bridge API."""
    try:
        if account_id and account_id != "all":
            accts = [_get_whatsapp_account(account_id)]
        else:
            with _get_db() as conn:
                rows = conn.execute("SELECT * FROM whatsapp_accounts WHERE enabled = 1").fetchall()
            if not rows:
                return {"status": "error", "error": "No active WhatsApp account configured."}
            accts = [dict(r) for r in rows]

        total_new = 0
        details = []
        errors = []
        for cfg in accts:
            if cfg.get("mode") == "meta_cloud":
                details.append(f"{cfg['label']}: Meta Cloud API receives messages via webhook.")
                continue
            client = WhatsAppClient(cfg)
            with httpx.Client(timeout=client.timeout) as hclient:
                if cfg.get("mode") == "waha":
                    chats_r = hclient.get(f"{client.base_url}/api/{client.session}/chats", headers=client._headers())
                    if chats_r.status_code >= 400:
                        errors.append(f"{cfg['label']}: HTTP {chats_r.status_code}")
                        continue
                    collected = []
                    for ch in (chats_r.json() if chats_r.text else [])[:10]:
                        cid = ch.get("id")
                        if isinstance(cid, dict):
                            cid = cid.get("_serialized") or ""
                        if not cid:
                            continue
                        mr = hclient.get(
                            f"{client.base_url}/api/{client.session}/chats/{cid}/messages",
                            params={"limit": max(1, min(limit, 20))},
                            headers=client._headers(),
                        )
                        if mr.status_code == 200:
                            collected.extend(client._parse_bridge_messages(mr.json()))
                    msgs = collected[:limit]
                elif cfg.get("mode") == "evolution":
                    r = hclient.post(
                        f"{client.base_url}/chat/findMessages/{client.session}",
                        headers=client._headers(),
                        json={"limit": limit},
                    )
                    if r.status_code >= 400:
                        errors.append(f"{cfg['label']}: HTTP {r.status_code}")
                        continue
                    data = r.json()
                    recs = data.get("messages", {}).get("records", data) if isinstance(data, dict) else data
                    msgs = client._parse_bridge_messages(recs)[:limit]
                else:
                    msgs = []

            new_cnt = _store_whatsapp_messages(cfg["id"], cfg.get("label") or cfg["id"], msgs)
            total_new += new_cnt
            details.append(f"{cfg['label']}: {new_cnt} new message(s)")

        if errors and not details:
            return {"status": "error", "error": "; ".join(errors)}
        return {"status": "success", "new_count": total_new, "errors": errors, "detail": "; ".join(details)}
    except Exception as exc:
        return {"status": "error", "error": f"WhatsApp Sync Error ({type(exc).__name__}): {exc}"}
