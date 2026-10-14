"""RG5 identity and K_gate gaps on a migrated scratch database.

G1  login over the rate limit performs no Argon2 work (SEC-RL-06, SEC-AUTH-09).
G2  an invalid reset token (malformed, unknown, expired, already used) performs no Argon2 work.
G3  ``POST /auth/register`` rejects control characters in the email with 422 before any limiter,
    hash or database write (RG2 M5 extended to register).
G6  ``python -m app.cli create-admin``: allowlist refusal, password checks, role/verification
    set, one ``admin.admin_created`` row in the system audit chain.
SEC-DB-15  a proof-checked call held in flight (row lock) shows only ``$n`` placeholders in
    ``pg_stat_activity.query`` (server-side binding): no proof MAC, no session token or hash.
    The same call forced to fail (lock timeout) leaves no MAC/token in the server log
    (SEC-DB-24 settings), while the primary error line is found (positive control).

Argon2 work is counted at the pwdlib layer (``PasswordHasher._hash``), below every wrapper, so
neither ``hash``, ``verify`` nor ``burn`` can do work unseen.
"""

from __future__ import annotations

import base64
import threading
import time
import uuid
from typing import Any

import pytest
from app.identity.tokens import new_token
from app.platform.ctxproof import CtxProof, Minter
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text

from tests.conftest import DbCluster
from tests.integration.identity.conftest import (
    PASSWORD,
    IdentityEnv,
    headers,
    ienv,
    login,
    register_and_verify,
)

__all__ = ["ienv"]

pytestmark = pytest.mark.db


@pytest.fixture
def argon2_calls(ienv: IdentityEnv, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    inner = ienv.app.state.identity.hasher._hash
    orig_hash, orig_verify = inner.hash, inner.verify

    def counted_hash(*a: Any, **k: Any) -> Any:
        calls.append("hash")
        return orig_hash(*a, **k)

    def counted_verify(*a: Any, **k: Any) -> Any:
        calls.append("verify")
        return orig_verify(*a, **k)

    monkeypatch.setattr(inner, "hash", counted_hash)
    monkeypatch.setattr(inner, "verify", counted_verify)
    return calls


def _bucket_total(ienv: IdentityEnv) -> int:
    return int(
        ienv.db.run("postgres", "SELECT COALESCE(sum(count), 0) FROM public.rate_limit_buckets")[0][
            0
        ]
    )


# --- G1 -----------------------------------------------------------------------------------------


@pytest.mark.sec("SEC-RL-06")
def test_login_over_the_limit_does_no_argon2_work(
    ienv: IdentityEnv, argon2_calls: list[str]
) -> None:
    with ienv.client() as client:
        register_and_verify(ienv, client, "g1@example.test")
        argon2_calls.clear()
        body = {"email": "g1@example.test", "password": "wrong wrong wrong 1"}
        under = []
        for _ in range(5):
            before = len(argon2_calls)
            r = client.post("/api/v1/auth/login", json=body, headers=headers())
            under.append((r.status_code, len(argon2_calls) - before))
        # positive control: each attempt under the limit verified exactly once
        assert under == [(401, 1)] * 5
        argon2_calls.clear()
        over = [client.post("/api/v1/auth/login", json=body, headers=headers()) for _ in range(3)]
        # the correct password over the limit is refused too, still without Argon2 work
        right = client.post(
            "/api/v1/auth/login",
            json={"email": "g1@example.test", "password": PASSWORD},
            headers=headers(),
        )
    assert [r.status_code for r in [*over, right]] == [429] * 4
    assert argon2_calls == []


# --- G2 -----------------------------------------------------------------------------------------


def test_invalid_reset_tokens_do_no_argon2_work(ienv: IdentityEnv, argon2_calls: list[str]) -> None:
    new_pw = "a brand new passphrase 77"
    with ienv.client() as client:
        register_and_verify(ienv, client, "g2@example.test")
        client.post(
            "/api/v1/auth/password/forgot", json={"email": "g2@example.test"}, headers=headers()
        )
        real = ienv.token_from_job_template("reset_password")

        def reset(token: str) -> int:
            r = client.post(
                "/api/v1/auth/password/reset",
                json={"token": token, "new_password": new_pw},
                headers=headers(),
            )
            return int(r.status_code)

        argon2_calls.clear()
        verify_token = new_token()[0]  # well-formed, unknown
        codes = [reset("x"), reset("!" * 43), reset(verify_token)]
        assert codes == [400, 400, 400]
        assert argon2_calls == []
        # expired real token: still no work
        ienv.db.admin(
            "UPDATE public.one_time_tokens SET expires_at = now() - interval '1 second' "
            "WHERE purpose = 'reset_password'"
        )
        assert reset(real) == 400
        assert argon2_calls == []
        # positive control: a fresh valid token does exactly one hash...
        ienv.db.admin("UPDATE public.one_time_tokens SET expires_at = now() + interval '1 hour'")
        assert reset(real) == 204
        assert argon2_calls == ["hash"]
        # ...and the now-consumed token does none
        argon2_calls.clear()
        assert reset(real) == 400
    assert argon2_calls == []


# --- G3 -----------------------------------------------------------------------------------------

CONTROL_EMAILS = [
    "a\u0000@example.test",  # NUL
    "a\u0007b@example.test",  # BEL
    "a@exa\u001bmple.test",  # ESC
    "a\u007f@example.test",  # DEL
    "a\nb@example.test",  # LF (log-line forgery)
    "a\rb@example.test",  # CR
    "a\tb@example.test",  # TAB
    "a@example.test\n",  # trailing LF
    "a\u0085b@example.test",  # NEL (C1)
    "a\u009bb@example.test",  # CSI (C1)
    "a‮b@example.test",  # RIGHT-TO-LEFT OVERRIDE (bidi)
    "a\u2028b@example.test",  # LINE SEPARATOR
]


@pytest.mark.parametrize("email", CONTROL_EMAILS, ids=lambda e: f"U+{max(map(ord, e)):04X}")
def test_register_rejects_control_characters_in_email(
    ienv: IdentityEnv, argon2_calls: list[str], email: str
) -> None:
    with ienv.client() as client:
        invite = ienv.invite()
        r = client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "password": PASSWORD,
                "terms_version": "1",
                "privacy_version": "1",
                "invite_code": invite,
            },
            headers=headers(),
        )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert email not in r.text
    assert argon2_calls == []
    assert _bucket_total(ienv) == 0
    assert ienv.db.run("postgres", "SELECT count(*) FROM public.users") == [(0,)]
    assert ienv.db.run("postgres", "SELECT count(*) FROM public.background_jobs") == [(0,)]


# --- G6 create-admin ----------------------------------------------------------------------------

ADMIN_PW = "owner chosen passphrase 2026"


@pytest.fixture
def cli_env(ienv: IdentityEnv, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Owner-CLI environment; yields the queue of answers getpass will return."""
    import getpass

    answers: list[str] = []
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", ienv.db.url("app_migrator"))
    # the owner CLI refuses the runtime DATABASE_URL (ienv set it for the app, already built)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": answers.pop(0))
    return answers


def _admin_rows(ienv: IdentityEnv) -> list[tuple[Any, ...]]:
    return ienv.db.run(
        "postgres",
        "SELECT id, email, email_normalized, role, status, email_verified_at IS NOT NULL, "
        "password_hash FROM public.users ORDER BY created_at",
    )


def _admin_audit(ienv: IdentityEnv) -> list[tuple[Any, ...]]:
    return ienv.db.run(
        "postgres",
        "SELECT scope, actor_type, subject_type, subject_id, outcome FROM public.audit_events "
        "WHERE action = 'admin.admin_created' ORDER BY seq",
    )


@pytest.mark.sec("SEC-ADM-05")
@pytest.mark.parametrize(
    ("allowlist", "email"),
    [
        (None, "owner@example.test"),
        ("", "owner@example.test"),
        ("someone@example.test", "owner@example.test"),
        ("owner@example.test", "owner@example.test.evil"),
        ("owner@example.test", "xowner@example.test"),
    ],
    ids=["unset", "empty", "other", "suffix", "prefix"],
)
def test_create_admin_refuses_emails_outside_the_allowlist(
    ienv: IdentityEnv,
    cli_env: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    allowlist: str | None,
    email: str,
) -> None:
    from app.cli import main

    if allowlist is None:
        monkeypatch.delenv("ADMIN_EMAIL_ALLOWLIST", raising=False)
    else:
        monkeypatch.setenv("ADMIN_EMAIL_ALLOWLIST", allowlist)
    cli_env += [ADMIN_PW, ADMIN_PW]
    assert main(["create-admin", "--email", email]) == 2
    out = capsys.readouterr()
    assert "ADMIN_EMAIL_ALLOWLIST" in out.err
    assert ADMIN_PW not in out.out + out.err
    assert _admin_rows(ienv) == []
    assert _admin_audit(ienv) == []


@pytest.mark.sec("SEC-ADM-05")
@pytest.mark.parametrize(
    ("first", "second", "reason"),
    [
        (ADMIN_PW, ADMIN_PW + "x", "passwords differ"),
        ("short pw", "short pw", "too_short"),
        ("PasswordPassword", "PasswordPassword", "too_common"),
    ],
    ids=["mismatch", "short", "common"],
)
def test_create_admin_refuses_bad_passwords(
    ienv: IdentityEnv,
    cli_env: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    first: str,
    second: str,
    reason: str,
) -> None:
    from app.cli import main

    monkeypatch.setenv("ADMIN_EMAIL_ALLOWLIST", "owner@example.test")
    cli_env += [first, second]
    assert main(["create-admin", "--email", "owner@example.test"]) == 2
    out = capsys.readouterr()
    assert reason in out.err
    assert first not in out.out + out.err
    assert _admin_rows(ienv) == []
    assert _admin_audit(ienv) == []


@pytest.mark.sec("SEC-ADM-05")
def test_create_admin_sets_role_verification_and_one_audit_row(
    ienv: IdentityEnv,
    cli_env: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from app.cli import main
    from app.identity.passwords import PasswordHasher

    # case- and whitespace-insensitive allowlist with several entries
    monkeypatch.setenv("ADMIN_EMAIL_ALLOWLIST", " other@example.test , Owner@Example.TEST ")
    cli_env += [ADMIN_PW, ADMIN_PW]
    assert main(["create-admin", "--email", "OWNER@example.test"]) == 0
    out = capsys.readouterr()
    assert out.out == "admin created\n"
    assert ADMIN_PW not in out.out + out.err
    assert "postgresql" not in out.out + out.err
    rows = _admin_rows(ienv)
    assert len(rows) == 1
    uid, email, norm, role, status, verified, pw_hash = rows[0]
    assert (email, norm, role, status, verified) == (
        "OWNER@example.test",
        "owner@example.test",
        "admin",
        "active",
        True,
    )
    assert pw_hash.startswith("$argon2id$")
    assert PasswordHasher(2).verify(ADMIN_PW, pw_hash)
    # audit_append_cli: system scope, actor_type 'admin' (0002 _system_wrapper), subject the user
    assert _admin_audit(ienv) == [("system", "admin", "user", uid, "success")]
    # the new admin can log in through the API
    with ienv.client() as client:
        r = client.post(
            "/api/v1/auth/login",
            json={"email": "owner@example.test", "password": ADMIN_PW},
            headers=headers(),
        )
    assert r.status_code == 200, r.text
    assert r.json()["user"]["role"] == "admin"


# --- SEC-DB-15: proofs absent from pg_stat_activity and the server log ---------------------------


@pytest.fixture
def minted(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, CtxProof]]:
    out: list[tuple[str, CtxProof]] = []
    original = Minter.mint

    def spy(self: Minter, op: str, principal: Any, subject: Any = ()) -> CtxProof:
        proof = original(self, op, principal, subject)
        out.append((op, proof))
        return proof

    monkeypatch.setattr(Minter, "mint", spy)
    return out


def _secret_forms(minted: list[tuple[str, CtxProof]], cookie: str) -> dict[str, str]:
    from app.identity.tokens import parse_token

    forms: dict[str, str] = {"cookie": cookie}
    token_hash = parse_token(cookie)
    assert token_hash is not None
    forms["cookie_hash_hex"] = token_hash.hex()
    for i, (op, proof) in enumerate(minted):
        forms[f"{op}[{i}].mac_hex"] = proof.mac.hex()
        forms[f"{op}[{i}].mac_b64"] = base64.b64encode(proof.mac).decode()
    return forms


class RowLock:
    """A superuser transaction holding ``FOR UPDATE`` on one sessions row."""

    def __init__(self, cluster: DbCluster, database: str, session_id: uuid.UUID) -> None:
        self._engine = create_engine(cluster.url("postgres", database), poolclass=pool.NullPool)
        self._conn = self._engine.connect()
        self._tx = self._conn.begin()
        self._conn.execute(
            text("SELECT 1 FROM public.sessions WHERE id = :i FOR UPDATE"), {"i": session_id}
        )

    def release(self) -> None:
        self._tx.rollback()
        self._conn.close()
        self._engine.dispose()


def _activity(cluster: DbCluster, database: str) -> list[tuple[Any, ...]]:
    return [
        tuple(r)
        for r in _admin_query(
            cluster,
            "SELECT usename, state, wait_event_type, query FROM pg_catalog.pg_stat_activity "
            "WHERE datname = :d AND pid <> pg_backend_pid()",
            d=database,
        )
    ]


def _admin_query(cluster: DbCluster, sql: str, **params: Any) -> list[Any]:
    engine = create_engine(cluster.url("postgres", "postgres"), poolclass=pool.NullPool)
    try:
        with engine.connect() as conn:
            return list(conn.execute(text(sql), params))
    finally:
        engine.dispose()


def _logout_in_thread(client: TestClient, csrf: str) -> tuple[threading.Thread, list[int]]:
    result: list[int] = []

    def run() -> None:
        result.append(client.post("/api/v1/auth/logout", headers=headers(csrf)).status_code)

    t = threading.Thread(target=run)
    t.start()
    return t, result


def _wait_for_blocked(cluster: DbCluster, database: str) -> list[tuple[Any, ...]]:
    deadline = time.monotonic() + 2.5  # app_api lock_timeout is 3 s
    while time.monotonic() < deadline:
        rows = _activity(cluster, database)
        if any(r[0] == "app_api" and r[2] == "Lock" for r in rows):
            return rows
        time.sleep(0.02)
    raise AssertionError("the proof-checked call never blocked on the row lock")


@pytest.mark.sec("SEC-DB-15")
def test_in_flight_proof_is_not_visible_in_pg_stat_activity(
    ienv: IdentityEnv, db_cluster: DbCluster, minted: list[tuple[str, CtxProof]]
) -> None:
    with ienv.client() as client:
        register_and_verify(ienv, client, "db15@example.test")
        csrf = login(client, "db15@example.test")
        cookie = str(client.cookies.get("__Host-session"))
        session_id = ienv.db.run("postgres", "SELECT id FROM public.sessions")[0][0]
        lock = RowLock(db_cluster, ienv.db.name, session_id)
        try:
            thread, result = _logout_in_thread(client, csrf)
            snapshot = _wait_for_blocked(db_cluster, ienv.db.name)
        finally:
            lock.release()
        thread.join(timeout=10)
    assert result == [204]
    blocked = [r[3] for r in snapshot if r[0] == "app_api" and r[2] == "Lock"]
    # positive control: the in-flight statement IS the proof-checked definer call...
    assert len(blocked) == 1
    assert "public.session_revoke(" in blocked[0]
    # ...and its values are server-side bound placeholders, not literals
    assert "$1" in blocked[0]
    assert "ctx_proof" in blocked[0]
    assert "session_revoke" in [op for op, _ in minted]
    texts = "\n".join(str(r[3]) for r in snapshot)
    leaks = [k for k, v in _secret_forms(minted, cookie).items() if v in texts]
    assert leaks == []


@pytest.mark.sec("SEC-DB-15")
def test_failing_proof_checked_call_leaves_no_proof_in_server_log(
    ienv: IdentityEnv, db_cluster: DbCluster, minted: list[tuple[str, CtxProof]]
) -> None:
    from tests.migrations.test_logging_settings import _read_log

    since = int(time.time()) - 1
    with ienv.client() as client:
        register_and_verify(ienv, client, "db15b@example.test")
        csrf = login(client, "db15b@example.test")
        cookie = str(client.cookies.get("__Host-session"))
        session_id = ienv.db.run("postgres", "SELECT id FROM public.sessions")[0][0]
        lock = RowLock(db_cluster, ienv.db.name, session_id)
        try:
            thread, result = _logout_in_thread(client, csrf)
            _wait_for_blocked(db_cluster, ienv.db.name)
            thread.join(timeout=10)  # held past app_api's 3 s lock_timeout
        finally:
            lock.release()
    assert len(result) == 1
    assert result[0] >= 500  # the proof-checked call failed server-side
    secrets_ = _secret_forms(minted, cookie)
    log = ""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        log = _read_log(since)
        if "canceling statement due to lock timeout" in log:
            break
        time.sleep(0.5)
    # positive control: the forced failure's primary error line is in the log we read
    assert "canceling statement due to lock timeout" in log
    assert [k for k, v in secrets_.items() if v in log] == []
    assert "session_revoke($" not in log  # no STATEMENT line (log_min_error_statement=panic)
    assert "parameters:" not in log
