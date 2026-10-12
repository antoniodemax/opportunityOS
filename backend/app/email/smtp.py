"""SMTP adapter (Mailpit locally; the provider in staging/production)."""

from __future__ import annotations

import smtplib
from email.message import EmailMessage as MimeMessage

from app.email.port import EmailMessage

SMTP_TIMEOUT_S = 10


class SmtpSender:
    def __init__(self, host: str, port: int, sender: str) -> None:
        self.host, self.port, self.sender = host, port, sender

    def send(self, message: EmailMessage) -> None:
        mime = MimeMessage()
        mime["From"] = self.sender
        mime["To"] = message.to
        mime["Subject"] = message.subject
        mime.set_content(message.body)
        with smtplib.SMTP(self.host, self.port, timeout=SMTP_TIMEOUT_S) as smtp:
            smtp.send_message(mime)
