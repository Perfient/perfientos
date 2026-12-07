"""
Async and sync SMTP client supporting local Postfix (localhost:25) or authenticated STARTTLS relays.
"""
from __future__ import annotations
import asyncio
import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Optional, Tuple

logger = logging.getLogger("perfient.communication_hub.smtp")

try:
    import aiosmtplib
    HAS_AIOSMTPLIB = True
except ImportError:
    HAS_AIOSMTPLIB = False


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
            tls_context = None
            if self.use_tls or self.start_tls:
                tls_context = ssl.create_default_context()
                if not self.validate_certs:
                    tls_context.check_hostname = False
                    tls_context.verify_mode = ssl.CERT_NONE

            try:
                await aiosmtplib.send(
                    msg,
                    hostname=self.hostname,
                    port=self.port,
                    use_tls=self.use_tls,
                    start_tls=self.start_tls,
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
            if self.use_tls:
                context = ssl.create_default_context() if self.validate_certs else ssl._create_unverified_context()
                server = smtplib.SMTP_SSL(self.hostname, self.port, timeout=self.timeout, context=context)
            else:
                server = smtplib.SMTP(self.hostname, self.port, timeout=self.timeout)

            with server:
                if self.start_tls and not self.use_tls:
                    context = ssl.create_default_context() if self.validate_certs else ssl._create_unverified_context()
                    server.starttls(context=context)

                if self.username and self.password:
                    server.login(self.username, self.password)

                server.send_message(msg, from_addr=sender, to_addrs=recipients)
            return True, "Email successfully dispatched via standard smtplib."
        except Exception as exc:
            logger.warning("smtplib sync dispatch failed (%s): %s", type(exc).__name__, exc)
            return False, f"SMTP Error ({type(exc).__name__}): {exc}"
