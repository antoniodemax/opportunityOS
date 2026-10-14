"""SMTP adapter (Mailpit locally; the provider in staging/production).

RG2 M6: ``starttls`` and ``implicit`` use ``ssl.create_default_context()`` (certificate and
hostname verification on) with a TLS 1.2 floor (RG5 review); ``none`` is plain SMTP and
settings allow it only in development/test. Credentials, when configured, are sent only
after TLS is up.
"""

from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage as MimeMessage
from typing import Literal

from app.email.port import EmailMessage

SMTP_TIMEOUT_S = 10
TlsMode = Literal["none", "starttls", "implicit"]


def tls_context() -> ssl.SSLContext:
    """Verifying client context (CERT_REQUIRED, hostname check) refusing TLS < 1.2."""
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


class SmtpSender:
    def __init__(
        self,
        host: str,
        port: int,
        sender: str,
        *,
        tls: TlsMode = "none",
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        if username and tls == "none":
            raise ValueError("SMTP credentials require TLS")
        self.host, self.port, self.sender = host, port, sender
        self.tls: TlsMode = tls
        self._username, self._password = username, password

    def __repr__(self) -> str:
        return f"SmtpSender(tls={self.tls!r}, <redacted>)"

    def _connect(self) -> smtplib.SMTP:
        if self.tls == "implicit":
            return smtplib.SMTP_SSL(
                self.host, self.port, timeout=SMTP_TIMEOUT_S, context=tls_context()
            )
        smtp = smtplib.SMTP(self.host, self.port, timeout=SMTP_TIMEOUT_S)
        if self.tls == "starttls":
            smtp.starttls(context=tls_context())
        return smtp

    def send(self, message: EmailMessage) -> None:
        mime = MimeMessage()
        mime["From"] = self.sender
        mime["To"] = message.to
        mime["Subject"] = message.subject
        mime.set_content(message.body)
        with self._connect() as smtp:
            if self._username and self._password:
                smtp.login(self._username, self._password)
            smtp.send_message(mime)
