"""Pure identity units (P1-T09/T10): Argon2 semaphore, settings role split, sealing, outbox,
limiter keys, CSRF helpers."""

from __future__ import annotations

import io
import json
import logging
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from app.email.outbox import OutboxRefused, OutboxSender
from app.email.port import EmailMessage
from app.email.seal import SealedEmail, SealError, generate_keypair, open_sealed, seal
from app.identity.csrf import csrf_token
from app.identity.passwords import MEMORY_COST_KIB, TIME_COST, PasswordHasher, password_problem
from app.platform.logging import JsonFormatter
from app.platform.ratelimit import aggregate_ip, limiter_key, trusted_client_ip
from app.platform.settings import SettingsError, load_settings

from tests.conftest import strong_secret

# --- Argon2 (SEC-AUTH-09) ------------------------------------------------------------------------


def test_argon2_parameters_meet_the_owasp_floor() -> None:
    hasher = PasswordHasher(2)
    assert MEMORY_COST_KIB >= 19 * 1024
    assert TIME_COST >= 2
    encoded = hasher.hash("a long enough passphrase")
    assert encoded.startswith("$argon2id$")
    assert "m=19456,t=2,p=1" in encoded
    assert hasher.dummy_hash.startswith("$argon2id$")
    assert "m=19456,t=2,p=1" in hasher.dummy_hash
    assert hasher.verify("a long enough passphrase", encoded)
    assert not hasher.verify("a long enough passphrase", None)  # dummy path never succeeds
    assert not hasher.verify("x", "not-a-hash")


@pytest.mark.sec("SEC-AUTH-09")
def test_a_burst_never_exceeds_the_semaphore() -> None:
    hasher = PasswordHasher(2)
    threads = [
        threading.Thread(target=hasher.hash, args=(f"burst password {i}",)) for i in range(8)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert hasher.peak <= 2
    assert hasher.active == 0


@pytest.mark.parametrize("bad", [1, 5])
def test_semaphore_size_is_bounded(bad: int) -> None:
    with pytest.raises(ValueError, match="concurrency"):
        PasswordHasher(bad)


def test_password_rules() -> None:
    assert password_problem("short") == "too_short"
    assert password_problem("x" * 129) == "too_long"
    assert password_problem("PasswordPassword") == "too_common"
    assert password_problem("correct horse battery 7") is None


# --- Settings role split (P1-T09 item 8) --------------------------------------------------------


def _worker_env(name: str) -> dict[str, str]:
    return {
        "APP_ENV": name,
        "EMAIL_ADAPTER": "smtp",
        "SMTP_HOST": "smtp.mail.internal",
        "SMTP_FROM": "noreply@opportunity.internal",
        "EMAIL_SEAL_PRIVATE_KEY": generate_keypair()[1],
    }


def test_worker_starts_with_only_its_own_variables(
    set_env: Callable[..., None], deployed_env_name: str
) -> None:
    set_env(**_worker_env(deployed_env_name))
    settings = load_settings("worker")
    assert settings.email_seal_private_key.get_secret_value()


@pytest.mark.parametrize("var", ["K_GATE_CURRENT", "K_GATE_PREVIOUS", "k_gate_other"])
def test_worker_refuses_any_gate_key(
    set_env: Callable[..., None], deployed_env_name: str, var: str
) -> None:
    set_env(**_worker_env(deployed_env_name), **{var: "1:" + "ab" * 32})
    with pytest.raises(SettingsError, match=var.upper()):
        load_settings("worker")


def test_worker_requires_the_private_key(
    set_env: Callable[..., None], deployed_env_name: str
) -> None:
    env = _worker_env(deployed_env_name)
    del env["EMAIL_SEAL_PRIVATE_KEY"]
    set_env(**env)
    with pytest.raises(SettingsError, match="EMAIL_SEAL_PRIVATE_KEY is missing"):
        load_settings("worker")


def test_api_refuses_the_private_key_and_requires_gate_key(
    deployed_env: Callable[..., None],
) -> None:
    deployed_env(EMAIL_SEAL_PRIVATE_KEY=generate_keypair()[1])
    with pytest.raises(SettingsError, match="EMAIL_SEAL_PRIVATE_KEY must not be present"):
        load_settings("api")


def test_api_requires_gate_key_and_csrf_secrets(
    deployed_env: Callable[..., None], monkeypatch: pytest.MonkeyPatch
) -> None:
    deployed_env()
    monkeypatch.delenv("K_GATE_CURRENT")
    monkeypatch.delenv("CSRF_HMAC_SECRET")
    with pytest.raises(SettingsError) as info:
        load_settings("api")
    assert "K_GATE_CURRENT is missing" in str(info.value)
    assert "CSRF_HMAC_SECRET is missing" in str(info.value)


# --- Sealing (SEC-DB-17, SEC-DB-26) -------------------------------------------------------------


def _sealed(pub: str, **over: object) -> tuple[SealedEmail, bytes]:
    msg = SealedEmail(
        job_id=uuid.uuid4(),
        template="verify_email",
        user_id=None,
        recipient_email_normalized="a@example.test",
        token="t" * 43,
        issued_at=datetime.now(UTC),
    )
    if over:
        msg = SealedEmail(**{**msg.__dict__, **over})
    return msg, seal(pub, msg)


@pytest.mark.sec("SEC-DB-26")
def test_seal_binding_and_age() -> None:
    pub, priv = generate_keypair()
    msg, ct = _sealed(pub)
    ok = open_sealed(
        priv, ct, job_id=msg.job_id, template="verify_email", user_id=None, created_at=msg.issued_at
    )
    assert ok.token == msg.token
    assert "t" * 43 not in repr(ok)
    for kwargs in (
        {"job_id": uuid.uuid4(), "template": "verify_email", "user_id": None},
        {"job_id": msg.job_id, "template": "reset_password", "user_id": None},
        {"job_id": msg.job_id, "template": "verify_email", "user_id": uuid.uuid4()},
    ):
        with pytest.raises(SealError):
            open_sealed(priv, ct, created_at=msg.issued_at, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(SealError):  # row created long after issue
        open_sealed(
            priv,
            ct,
            job_id=msg.job_id,
            template="verify_email",
            user_id=None,
            created_at=msg.issued_at + timedelta(minutes=10),
        )
    old, ct_old = _sealed(
        pub, template="reset_password", issued_at=datetime.now(UTC) - timedelta(hours=2)
    )
    with pytest.raises(SealError):
        open_sealed(
            priv,
            ct_old,
            job_id=old.job_id,
            template="reset_password",
            user_id=None,
            created_at=old.issued_at,
        )


@pytest.mark.sec("SEC-DB-17")
def test_the_public_key_alone_cannot_open() -> None:
    pub, _ = generate_keypair()
    _, other_priv = generate_keypair()
    msg, ct = _sealed(pub)
    with pytest.raises(SealError):
        open_sealed(
            other_priv,
            ct,
            job_id=msg.job_id,
            template="verify_email",
            user_id=None,
            created_at=msg.issued_at,
        )
    assert b"t" * 43 not in ct


# --- Outbox (SEC-OPS-01) -------------------------------------------------------------------------


@pytest.mark.parametrize("env", ["staging", "production"])
def test_outbox_refused_outside_local(env: str) -> None:
    with pytest.raises(OutboxRefused):
        OutboxSender(env)


@pytest.mark.parametrize(("env", "logged"), [("development", True), ("test", False)])
def test_dev_link_logged_only_in_development(env: str, logged: bool) -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    lg = logging.getLogger("app.email")
    lg.addHandler(handler)
    lg.setLevel(logging.INFO)
    try:
        OutboxSender(env).send(
            EmailMessage(to="a@example.test", subject="s", body="b", link="https://x/#token=abc")
        )
    finally:
        lg.removeHandler(handler)
    lines = [json.loads(x) for x in stream.getvalue().splitlines()]
    assert any("#token=abc" in str(x.get("dev_link", "")) for x in lines) is logged


def test_link_field_is_dropped_from_any_other_logger() -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    lg = logging.getLogger("app.other")
    lg.addHandler(handler)
    try:
        lg.warning("x", extra={"event": "email.outbox_dev_link", "dev_link": "secret-link"})
    finally:
        lg.removeHandler(handler)
    assert "secret-link" not in stream.getvalue()


# --- Limiter keys and client IP (SEC-RL-05..07) -------------------------------------------------


@pytest.mark.sec("SEC-RL-05")
def test_forwarded_ip_trusted_only_with_the_edge_secret() -> None:
    secret = strong_secret()
    hdrs = {"x-forwarded-for": "203.0.113.9, 10.0.0.1", "x-edge-auth": secret}
    assert trusted_client_ip(hdrs, secret) == "203.0.113.9"
    assert trusted_client_ip({**hdrs, "x-edge-auth": "wrong"}, secret) is None
    assert trusted_client_ip({"x-forwarded-for": "203.0.113.9"}, secret) is None
    assert trusted_client_ip(hdrs, "") is None  # no secret configured: per-IP limits off


@pytest.mark.sec("SEC-RL-07")
def test_ipv6_aggregates_to_slash_64() -> None:
    a = aggregate_ip("2001:db8:1:2:aaaa::1")
    b = aggregate_ip("2001:db8:1:2:ffff::9")
    assert a == b == "2001:db8:1:2::/64"
    assert aggregate_ip("::ffff:198.51.100.7") == "198.51.100.7"
    assert aggregate_ip("not-an-ip") is None


@pytest.mark.sec("SEC-RL-06")
def test_limiter_keys_are_peppered_hmacs() -> None:
    k1 = limiter_key("pepper-one-" * 4, "email", "a@example.test")
    k2 = limiter_key("pepper-two-" * 4, "email", "a@example.test")
    assert len(k1) == 32
    assert k1 != k2
    assert b"a@example" not in k1


def test_csrf_token_is_bound_to_the_session() -> None:
    s = strong_secret()
    a, b = uuid.uuid4(), uuid.uuid4()
    assert csrf_token(s, a) != csrf_token(s, b)
    assert csrf_token(s, a) == csrf_token(s, a)
