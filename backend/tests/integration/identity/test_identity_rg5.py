"""RG5 identity/privacy definer gaps (APR-T-59, APR-T-68, SEC-SES-06, FR-PRIV-3.2).

- G5: email verification revokes every existing session of the user (API_SPEC 1.2/3.1,
  SECURITY SEC-SES-06; ``email_verify_complete`` revokes in the definer);
- ``user_set_status``: forged/expired proof, wrong status, GUC switch (APR-T-68), and the race
  with a concurrent owner-CLI suspension (RG5 L: the request must not be created and ``ok``
  returned when the user's status changed under it; fixed in migration 0009);
- ``password_change`` under a GUC switch (APR-T-68);
- a new policy version blocks verified routes with 403 ``POLICY_ACCEPTANCE_REQUIRED`` until the
  user accepts it (FR-PRIV-3.2).
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
import uuid
from dataclasses import replace

import pytest
from app.identity import repo as identity_repo
from app.identity.sessions import set_principal_gucs
from app.platform.ctxproof import Minter
from app.platform.tenancy import RequestContext
from app.privacy import repo as privacy_repo
from sqlalchemy import text

from tests.integration.conftest import Db, add_user
from tests.integration.identity.conftest import (
    PASSWORD,
    IdentityEnv,
    headers,
    login,
    register_and_verify,
)
from tests.integration.identity.test_identity_definers import (
    _expired,
    _forged,
    _session_for,
    minter,
)

__all__ = ["minter"]


# --- G5: verification revokes existing sessions -------------------------------------------------


@pytest.mark.sec("SEC-SES-06")
def test_email_verification_revokes_every_existing_session(ienv: IdentityEnv) -> None:
    code = ienv.invite()
    with ienv.client() as first, ienv.client() as second:
        r = first.post(
            "/api/v1/auth/register",
            json={
                "email": "g5@example.test",
                "password": PASSWORD,
                "terms_version": "1",
                "privacy_version": "1",
                "invite_code": code,
            },
            headers=headers(),
        )
        assert r.status_code == 202, r.text
        token = ienv.token_from_latest_job()
        login(first, "g5@example.test")  # unverified sessions on two devices
        login(second, "g5@example.test")
        assert first.get("/api/v1/auth/session").status_code == 200
        assert second.get("/api/v1/auth/session").status_code == 200
        r = first.post("/api/v1/auth/verify-email", json={"token": token}, headers=headers())
        assert r.status_code == 204, r.text
        assert first.get("/api/v1/auth/session").status_code == 401
        assert second.get("/api/v1/auth/session").status_code == 401
    live = ienv.db.run("postgres", "SELECT count(*) FROM public.sessions WHERE revoked_at IS NULL")
    assert live == [(0,)]


# --- user_set_status definer cases ---------------------------------------------------------------


def _reauthed(db: Db, minter: Minter, user: uuid.UUID) -> RequestContext:
    ctx, _ = _session_for(db, minter, user)
    with db.factory("app_api")() as s, s.begin():
        set_principal_gucs(s, ctx)
        at = identity_repo.session_set_reauth(s, minter.mint("session_set_reauth", ctx))
    assert at is not None
    return replace(ctx, reauth_at=at)


def _requests(db: Db) -> int:
    return int(db.run("postgres", "SELECT count(*) FROM public.deletion_requests")[0][0])


def _set_status(
    db: Db, ctx: RequestContext, minter: Minter, *, status: str = "deletion_requested", **kw: object
) -> str:
    token_hash = hashlib.sha256(secrets.token_bytes(32)).digest()
    proof = minter.mint("user_set_status", ctx, (status, token_hash.hex()))
    variant = kw.get("variant")
    if variant == "forged":
        proof = _forged(proof)
    elif variant == "expired":
        proof = _expired(proof)
    guc_ctx = kw.get("guc_ctx", ctx)
    assert isinstance(guc_ctx, RequestContext)
    with db.factory("app_api")() as s, s.begin():
        set_principal_gucs(s, guc_ctx)
        return privacy_repo.user_set_status(s, status, token_hash, proof).outcome


@pytest.mark.sec("APR-T-59")
@pytest.mark.parametrize("variant", ["forged", "expired"])
def test_user_set_status_refuses_a_bad_proof(db: Db, minter: Minter, variant: str) -> None:
    user, _ = add_user(db, verified=True)
    ctx = _reauthed(db, minter, user)
    assert _set_status(db, ctx, minter, variant=variant) == "denied"
    assert _requests(db) == 0
    assert db.run("postgres", "SELECT status FROM public.users") == [("active",)]


def test_user_set_status_accepts_only_deletion_requested(db: Db, minter: Minter) -> None:
    user, _ = add_user(db, verified=True)
    ctx = _reauthed(db, minter, user)
    for status in ("suspended", "active", "deleted"):
        assert _set_status(db, ctx, minter, status=status) == "invalid"
    assert _requests(db) == 0
    assert _set_status(db, ctx, minter) == "ok"  # control: the genuine transition works
    assert _requests(db) == 1


@pytest.mark.sec("APR-T-68")
def test_user_set_status_with_switched_gucs_is_denied(db: Db, minter: Minter) -> None:
    alice, _ = add_user(db, verified=True)
    bob, _ = add_user(db, verified=True)
    ctx_a = _reauthed(db, minter, alice)
    ctx_b = _reauthed(db, minter, bob)
    assert _set_status(db, ctx_a, minter, guc_ctx=ctx_b) == "denied"
    assert _requests(db) == 0
    assert db.run("postgres", "SELECT DISTINCT status FROM public.users") == [("active",)]


@pytest.mark.sec("APR-T-68")
def test_password_change_with_switched_gucs_is_denied(db: Db, minter: Minter) -> None:
    alice, _ = add_user(db, verified=True)
    bob, _ = add_user(db, verified=True)
    ctx_a = _reauthed(db, minter, alice)
    ctx_b = _reauthed(db, minter, bob)
    new_sid, new_hash = uuid.uuid4(), secrets.token_bytes(32)
    proof = minter.mint("password_change", ctx_a, (str(new_sid), new_hash.hex()))
    with db.factory("app_api")() as s, s.begin():
        set_principal_gucs(s, ctx_b)  # injected SQL switches the GUCs to bob
        out = identity_repo.password_change(s, "$argon2id$v=19$new", new_sid, new_hash, proof)
    assert out == "denied"
    assert db.run("postgres", "SELECT count(*) FROM public.sessions WHERE id = :s", s=new_sid) == [
        (0,)
    ]
    assert db.run(
        "postgres", "SELECT count(*) FROM public.sessions WHERE revoked_at IS NOT NULL"
    ) == [(0,)]


def _wait_for_lock_wait(db: Db, timeout: float = 10.0, *, waiters: int = 1) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        waiting = db.run(
            "postgres",
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
            "AND wait_event_type = 'Lock'",
        )
        if waiting[0][0] >= waiters:
            return
        time.sleep(0.02)
    raise AssertionError(f"expected {waiters} lock waiter(s)")


# Ids that sort before / after any random uuid4 (DATABASE_SCHEMA 2.6: several rows in id order).
_LOW_SESSION = uuid.UUID("00000000-0000-4000-8000-000000000001")
_HIGH_SESSION = uuid.UUID("ffffffff-ffff-4fff-bfff-ffffffffffff")


def _extra_session(db: Db, user: uuid.UUID, sid: uuid.UUID) -> None:
    with db.conn("app_migrator") as conn, conn.begin():
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user)})
        conn.execute(
            text(
                "INSERT INTO public.sessions (id, user_id, token_hash, created_at, last_seen_at, "
                "idle_expires_at, absolute_expires_at) VALUES (:i, :u, :h, now(), now(), "
                "now() + interval '30 minutes', now() + interval '8 hours')"
            ),
            {"i": sid, "u": user, "h": secrets.token_bytes(32)},
        )


@pytest.mark.parametrize("sessions", [1, 3])
def test_suspension_and_deletion_request_cannot_deadlock(
    db: Db, minter: Minter, sessions: int
) -> None:
    """RG5 L1: both ``cli_user_set_suspended`` and ``user_set_status`` follow lock order 2.6:
    the user's sessions in id order, then users. Forced interleaving: a third connection holds
    the session row that is PHYSICALLY first (the reauthed session, inserted first); the
    deletion request queues on it, then the suspension.
    - 1 session: the 0008 suspension order (users first) deadlocks when the row is released.
    - 3 sessions (one with a smaller id inserted after it): a deletion request that revoked in
      scan order would wait on the held row holding nothing while the suspension locks the
      smaller-id row first; on release each then waits for the other (40P01). With the id-order
      ``FOR UPDATE`` in ``user_set_status`` the request takes the smaller-id row first."""
    from app import cli_admin
    from sqlalchemy import create_engine, pool

    user, _ = add_user(db, verified=True, email="dl@example.test")
    ctx = _reauthed(db, minter, user)
    if sessions == 3:
        _extra_session(db, user, _LOW_SESSION)
        _extra_session(db, user, _HIGH_SESSION)
        assert ctx.session_id is not None
        assert _LOW_SESSION < ctx.session_id < _HIGH_SESSION
    results: dict[str, object] = {}
    engine = create_engine(db.url("app_migrator"), poolclass=pool.NullPool)

    def request_deletion() -> None:
        try:
            results["deletion"] = _set_status(db, ctx, minter)
        except Exception as exc:  # surfaced by the assertion below
            results["deletion_error"] = exc

    def suspend() -> None:
        try:
            results["suspend"] = cli_admin.user_set_suspended(
                engine, email="dl@example.test", suspend=True
            )
        except Exception as exc:  # surfaced by the assertion below
            results["suspend_error"] = exc

    try:
        with db.conn("postgres") as holder:
            tx = holder.begin()
            holder.execute(
                text("SELECT 1 FROM public.sessions WHERE id = :s FOR UPDATE"),
                {"s": ctx.session_id},
            )
            first = threading.Thread(target=request_deletion)
            first.start()
            _wait_for_lock_wait(db, waiters=1)
            second = threading.Thread(target=suspend)
            second.start()
            _wait_for_lock_wait(db, waiters=2)
            tx.rollback()
            first.join(timeout=30)
            second.join(timeout=30)
    finally:
        engine.dispose()
    errors = [str(v) for k, v in results.items() if k.endswith("_error")]
    assert not any("deadlock" in e for e in errors), errors
    assert results.get("deletion") == "ok", results
    # the request committed first: the suspension then finds the user not active (refused)
    assert "not active" in str(results.get("suspend_error", "")), results
    assert db.run("postgres", "SELECT status FROM public.users") == [("deletion_requested",)]
    assert _requests(db) == 1
    assert db.run("postgres", "SELECT count(*) FROM public.sessions WHERE revoked_at IS NULL") == [
        (0,)
    ]


def test_deletion_request_racing_a_cli_suspension_is_refused(db: Db, minter: Minter) -> None:
    """RG5 L: the status read in ``user_set_status`` is unlocked; a suspension that commits
    while the request waits must make it fail (no request, no audit), never return ``ok``."""
    user, _ = add_user(db, verified=True, email="race@example.test")
    ctx = _reauthed(db, minter, user)
    outcome: dict[str, object] = {}

    def request_deletion() -> None:
        try:
            outcome["value"] = _set_status(db, ctx, minter)
        except Exception as exc:  # surfaced by the assertion below
            outcome["error"] = exc

    with db.conn("app_migrator") as cli_conn:
        tx = cli_conn.begin()
        suspended = cli_conn.execute(
            text("SELECT o_outcome FROM public.cli_user_set_suspended('race@example.test', true)")
        ).scalar_one()
        assert suspended == "ok"
        worker = threading.Thread(target=request_deletion)
        worker.start()
        try:
            _wait_for_lock_wait(db)
        finally:
            tx.commit()
        worker.join(timeout=30)
    assert "error" not in outcome, outcome
    assert outcome["value"] == "invalid"
    assert _requests(db) == 0
    assert db.run("postgres", "SELECT status FROM public.users") == [("suspended",)]
    audited = db.run(
        "postgres",
        "SELECT count(*) FROM public.audit_events WHERE action = 'privacy.deletion_requested'",
    )
    assert audited == [(0,)]


# --- FR-PRIV-3.2: a new policy version must be accepted ------------------------------------------


def test_new_policy_version_requires_acceptance_then_clears(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        register_and_verify(ienv, client, "policy@example.test")
        csrf = login(client, "policy@example.test")
        assert client.get("/api/v1/me/policy-acceptances").status_code == 200
        with ienv.db.conn("postgres") as conn, conn.begin():  # the owner publishes terms v2
            conn.execute(
                text("UPDATE public.policy_documents SET is_current = false WHERE kind = 'terms'")
            )
            conn.execute(
                text(
                    "INSERT INTO public.policy_documents (id, kind, version, content_sha256, "
                    "effective_at, is_current) VALUES (gen_random_uuid(), 'terms', '2', :h, "
                    "now(), true)"
                ),
                {"h": hashlib.sha256(b"terms v2").digest()},
            )
        r = client.get("/api/v1/me/policy-acceptances")
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "POLICY_ACCEPTANCE_REQUIRED"
        session = client.get("/api/v1/auth/session")
        assert session.status_code == 200
        assert session.json()["policy_acceptance_required"] is True
        stale = client.post(
            "/api/v1/me/policy-acceptances",
            json={"terms_version": "1", "privacy_version": "1"},
            headers=headers(csrf),
        )
        assert stale.status_code == 422
        assert client.get("/api/v1/me/policy-acceptances").status_code == 403
        r = client.post(
            "/api/v1/me/policy-acceptances",
            json={"terms_version": "2", "privacy_version": "1"},
            headers=headers(csrf),
        )
        assert r.status_code == 204, r.text
        r = client.get("/api/v1/me/policy-acceptances")
        assert r.status_code == 200
        versions = {(i["kind"], i["version"]) for i in r.json()["items"]}
        assert ("terms", "2") in versions
        assert client.get("/api/v1/auth/session").json()["policy_acceptance_required"] is False
