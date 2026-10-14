"""RG5 G4: the implicit-TLS SMTP path (``SMTP_TLS=implicit``, SMTP_SSL) verifies certificates.

RG2 M6 covered STARTTLS; this pins the other TLS mode. ``smtplib.SMTP_SSL`` is replaced by a
fake that records its constructor arguments: the adapter must pass an ``ssl.SSLContext`` with
``CERT_REQUIRED`` and hostname checking, the configured host/port/timeout, never fall back to
plain ``smtplib.SMTP``, never call ``starttls`` on an already-encrypted connection, and log in
only on that TLS connection.
"""

from __future__ import annotations

import smtplib
import ssl
from typing import Any, ClassVar

import pytest
from app.email import smtp as smtp_mod
from app.email.port import EmailMessage


class _FakeSSL:
    instances: ClassVar[list[_FakeSSL]] = []

    def __init__(self, host: str, port: int, **kwargs: Any) -> None:
        self.host, self.port, self.kwargs = host, port, kwargs
        self.calls: list[str] = ["connect"]
        _FakeSSL.instances.append(self)

    def __enter__(self) -> _FakeSSL:
        return self

    def __exit__(self, *a: object) -> None:
        self.calls.append("quit")

    def starttls(self, *a: object, **k: object) -> None:  # pragma: no cover - must not run
        raise AssertionError("starttls on an implicit-TLS connection")

    def login(self, user: str, password: str) -> None:
        self.calls.append(f"login:{user}")

    def send_message(self, msg: Any) -> None:
        self.calls.append(f"send:{msg['To']}")


class _NoPlain:
    def __init__(self, *a: object, **k: object) -> None:
        raise AssertionError("plain smtplib.SMTP used in implicit mode")


@pytest.fixture
def fake_ssl(monkeypatch: pytest.MonkeyPatch) -> type[_FakeSSL]:
    _FakeSSL.instances = []
    monkeypatch.setattr(smtplib, "SMTP_SSL", _FakeSSL)
    monkeypatch.setattr(smtplib, "SMTP", _NoPlain)
    return _FakeSSL


def test_implicit_tls_verifies_certificates_and_hostname(fake_ssl: type[_FakeSSL]) -> None:
    sender = smtp_mod.SmtpSender(
        "smtp.mail.internal",
        465,
        "noreply@x.test",
        tls="implicit",
        username="mailer",
        password="p" * 24,
    )
    sender.send(EmailMessage(to="b@x.test", subject="s", body="b"))
    (conn,) = fake_ssl.instances
    assert (conn.host, conn.port) == ("smtp.mail.internal", 465)
    assert conn.kwargs["timeout"] == smtp_mod.SMTP_TIMEOUT_S
    context = conn.kwargs.get("context")
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert conn.calls == ["connect", "login:mailer", "send:b@x.test", "quit"]


def test_implicit_tls_without_credentials_never_logs_in(fake_ssl: type[_FakeSSL]) -> None:
    smtp_mod.SmtpSender("h.test", 465, "a@x.test", tls="implicit").send(
        EmailMessage(to="c@x.test", subject="s", body="b")
    )
    (conn,) = fake_ssl.instances
    assert conn.calls == ["connect", "send:c@x.test", "quit"]
    assert conn.kwargs["context"].verify_mode == ssl.CERT_REQUIRED


def test_implicit_tls_context_comes_from_create_default_context(
    fake_ssl: type[_FakeSSL], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The context handed to SMTP_SSL is the one ``ssl.create_default_context()`` built (CA
    store loaded), not a hand-made permissive context."""
    made: list[ssl.SSLContext] = []
    real = ssl.create_default_context

    def spy(*a: Any, **k: Any) -> ssl.SSLContext:
        ctx = real(*a, **k)
        made.append(ctx)
        return ctx

    monkeypatch.setattr(ssl, "create_default_context", spy)
    smtp_mod.SmtpSender("h.test", 465, "a@x.test", tls="implicit").send(
        EmailMessage(to="c@x.test", subject="s", body="b")
    )
    (conn,) = fake_ssl.instances
    assert len(made) == 1
    assert conn.kwargs["context"] is made[0]
