"""SMTP transport security floor: TLS 1.2 or newer for STARTTLS and implicit TLS, with
certificate and hostname verification on (RG2 M6, RG5 review). No socket is opened."""

from __future__ import annotations

import ssl
from typing import Any, ClassVar

import pytest
from app.email import smtp as smtp_mod
from app.email.port import EmailMessage
from app.email.smtp import SmtpSender


class _FakeSmtp:
    contexts: ClassVar[list[ssl.SSLContext]] = []

    def __init__(self, *args: Any, context: ssl.SSLContext | None = None, **kw: Any) -> None:
        if context is not None:
            _FakeSmtp.contexts.append(context)

    def starttls(self, *, context: ssl.SSLContext) -> None:
        _FakeSmtp.contexts.append(context)

    def login(self, *_: Any) -> None:
        pass

    def send_message(self, *_: Any) -> None:
        pass

    def __enter__(self) -> _FakeSmtp:
        return self

    def __exit__(self, *_: object) -> None:
        pass


@pytest.mark.parametrize("mode", ["starttls", "implicit"])
def test_tls_context_requires_tls_1_2_and_verifies(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    _FakeSmtp.contexts = []
    monkeypatch.setattr(smtp_mod.smtplib, "SMTP", _FakeSmtp)
    monkeypatch.setattr(smtp_mod.smtplib, "SMTP_SSL", _FakeSmtp)
    sender = SmtpSender("smtp.example.test", 587, "noreply@example.test", tls=mode)  # type: ignore[arg-type]
    sender.send(EmailMessage(to="a@example.test", subject="s", body="b"))
    (context,) = _FakeSmtp.contexts
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
