"""``EMAIL_ADAPTER=disabled`` (staging before B-04; IMPLEMENTATION_PLAN "staging sends no real
email (features.email=false)").

- allowed in development, test and staging; refused in production (a production deployment
  must deliver verification, reset and deletion-status mail);
- needs no SMTP host, sender or credentials (API and worker);
- ``/meta/features.email`` is false;
- the worker never sends: a ``send_email`` job fails permanently with
  ``EmailDisabled:EMAIL_DISABLED`` (dead, sealed secret cleared), never touching a socket.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from app.email.disabled import DisabledSender, EmailDisabled
from app.email.port import EmailMessage
from app.platform.settings import SettingsError, load_settings
from app.queue.errors import PermanentJobError, format_last_error

from tests.conftest import _valid_deployed

Env = Callable[..., None]
_SMTP_VARS = ("SMTP_HOST", "SMTP_FROM", "SMTP_TLS")


def _deployed_disabled(set_env: Env, monkeypatch: pytest.MonkeyPatch, app_env: str) -> None:
    values = _valid_deployed(app_env)
    for name in _SMTP_VARS:
        values.pop(name)
    values["EMAIL_ADAPTER"] = "disabled"
    set_env(**values)
    for name in _SMTP_VARS:
        monkeypatch.delenv(name, raising=False)


def _worker_env(set_env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.email.seal import generate_keypair

    for name in ("K_GATE_CURRENT", "EMAIL_SEAL_PUBLIC_KEY", "CSRF_HMAC_SECRET", "LIMITER_PEPPER"):
        monkeypatch.delenv(name, raising=False)
    set_env(
        EMAIL_SEAL_PRIVATE_KEY=generate_keypair()[1],
        DELETION_LEDGER_PATH="/var/lib/opportunity/deletion-ledger.jsonl",
    )


def test_staging_api_and_worker_start_with_email_disabled(
    set_env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _deployed_disabled(set_env, monkeypatch, "staging")
    api = load_settings("api")
    assert api.email_adapter == "disabled"
    assert api.email_configured is False
    _worker_env(set_env, monkeypatch)
    worker = load_settings("worker")  # no SMTP_USERNAME/SMTP_PASSWORD needed
    assert worker.email_adapter == "disabled"


@pytest.mark.parametrize("role", ["api", "worker"])
def test_production_refuses_email_disabled(
    set_env: Env, monkeypatch: pytest.MonkeyPatch, role: str
) -> None:
    _deployed_disabled(set_env, monkeypatch, "production")
    if role == "worker":
        _worker_env(set_env, monkeypatch)
    with pytest.raises(SettingsError) as info:
        load_settings(role)  # type: ignore[arg-type]
    assert "EMAIL_ADAPTER=disabled" in str(info.value)


@pytest.mark.parametrize("app_env", ["development", "test"])
def test_local_envs_allow_email_disabled(set_env: Env, app_env: str) -> None:
    set_env(APP_ENV=app_env, EMAIL_ADAPTER="disabled")
    assert load_settings().email_adapter == "disabled"


def test_features_email_is_false_when_disabled(set_env: Env) -> None:
    from app.main import create_app
    from fastapi.testclient import TestClient

    set_env(EMAIL_ADAPTER="disabled", SMTP_HOST="mailpit", SMTP_FROM="a@b.internal")
    with TestClient(create_app()) as client:
        assert client.get("/api/v1/meta/features").json()["email"] is False


def test_worker_uses_the_disabled_sender_which_never_opens_a_socket(
    set_env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    import smtplib

    from app.worker.__main__ import email_sender

    def boom(*_: object, **__: object) -> None:
        raise AssertionError("no SMTP connection may be opened")

    monkeypatch.setattr(smtplib, "SMTP", boom)
    monkeypatch.setattr(smtplib, "SMTP_SSL", boom)
    set_env(EMAIL_ADAPTER="disabled", SMTP_HOST="mailpit", SMTP_FROM="a@b.internal")
    sender = email_sender(load_settings("worker"))
    assert isinstance(sender, DisabledSender)
    with pytest.raises(EmailDisabled) as info:
        sender.send(EmailMessage(to="a@example.test", subject="s", body="b", link="x"))
    assert isinstance(info.value, PermanentJobError)
    assert format_last_error(info.value) == "EmailDisabled:EMAIL_DISABLED"
