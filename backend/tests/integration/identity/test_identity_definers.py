"""Identity definers and grants as raw app roles (P1-T10 acceptance 0; DATABASE_SCHEMA 2.5,
3.6; APR-T-59, APR-T-60, APR-T-68, APR-T-70, SEC-DB-05, SEC-DB-06, SEC-DB-14, SEC-DB-18,
SEC-DB-20, SEC-DB-25)."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from app.identity import repo
from app.identity.sessions import load_context, set_principal_gucs
from app.platform.ctxproof import CtxProof, Minter, PresessionBinding
from app.platform.tenancy import RequestContext
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from tests.integration.conftest import Db, add_user


@pytest.fixture
def minter(db: Db) -> Minter:
    key = secrets.token_bytes(32)
    with db.conn("app_migrator") as conn, conn.begin():
        conn.execute(text("INSERT INTO public.gate_keys (key_id, key) VALUES (1, :k)"), {"k": key})
    return Minter(f"1:{key.hex()}")


def _session_for(db: Db, minter: Minter, user: uuid.UUID) -> tuple[RequestContext, bytes]:
    token_hash = hashlib.sha256(secrets.token_bytes(32)).digest()
    sid = uuid.uuid4()
    factory = db.factory("app_api")
    with factory() as s, s.begin():
        proof = minter.mint(
            "session_create", PresessionBinding(user_id=user, session_id=sid), (token_hash.hex(),)
        )
        assert (
            repo.session_create(
                s,
                session_id=sid,
                user_id=user,
                token_hash=token_hash,
                user_agent_summary=None,
                proof=proof,
            )
            == "created"
        )
    return (
        RequestContext(
            user_id=user, role="user", session_id=sid, email_verified=True, reauth_at=None
        ),
        token_hash,
    )


def _forged(proof: CtxProof) -> CtxProof:
    return CtxProof(proof.key_id, proof.exp, bytes(32))


def _expired(proof: CtxProof) -> CtxProof:
    return CtxProof(proof.key_id, datetime.now(UTC) - timedelta(seconds=1), proof.mac)


@pytest.mark.sec("APR-T-59")
@pytest.mark.parametrize(
    "variant", ["forged", "expired", "wrong_op", "wrong_subject", "far_future"]
)
def test_session_create_refuses_bad_proofs(db: Db, minter: Minter, variant: str) -> None:
    user, _ = add_user(db)
    sid = uuid.uuid4()
    token_hash = secrets.token_bytes(32)
    binding = PresessionBinding(user_id=user, session_id=sid)
    good = minter.mint("session_create", binding, (token_hash.hex(),))
    proof = {
        "forged": _forged(good),
        "expired": _expired(good),
        "wrong_op": minter.mint("session_touch", binding, (token_hash.hex(),)),
        "wrong_subject": minter.mint("session_create", binding, ("00" * 32,)),
        "far_future": CtxProof(good.key_id, datetime.now(UTC) + timedelta(hours=1), good.mac),
    }[variant]
    with db.factory("app_api")() as s, s.begin():
        out = repo.session_create(
            s,
            session_id=sid,
            user_id=user,
            token_hash=token_hash,
            user_agent_summary=None,
            proof=proof,
        )
    assert out == "denied"
    assert db.run("postgres", "SELECT count(*) FROM public.sessions") == [(0,)]


@pytest.mark.sec("APR-T-59")
def test_presession_definers_refuse_a_forged_proof_and_change_nothing(
    db: Db, minter: Minter
) -> None:
    user, _ = add_user(db, email="victim@example.test")
    th = secrets.token_bytes(32)
    forged = CtxProof(1, datetime.now(UTC) + timedelta(seconds=60), bytes(32))
    with db.factory("app_api")() as s, s.begin():
        assert repo.auth_lookup_user(s, "victim@example.test", forged) is None
        repo.token_issue(s, "reset_password", "victim@example.test", th, forged)
        assert repo.email_verify_complete(s, th, forged) == "denied"
        assert repo.password_reset_complete(s, th, "$argon2id$x", forged) == "denied"
        assert (
            repo.user_register(
                s,
                user_id=uuid.uuid4(),
                email="x@example.test",
                email_normalized="x@example.test",
                password_hash="$argon2id$x",
                invite_code_hash=th,
                terms_document_id=uuid.uuid4(),
                privacy_document_id=uuid.uuid4(),
                verify_token_hash=th,
                proof=forged,
            )
            == "denied"
        )
    assert db.run("postgres", "SELECT count(*) FROM public.one_time_tokens") == [(0,)]
    assert db.run("postgres", "SELECT count(*) FROM public.users") == [(1,)]
    # the genuine proof works (control)
    with db.factory("app_api")() as s, s.begin():
        found = repo.auth_lookup_user(
            s,
            "victim@example.test",
            minter.mint("auth_lookup_user", PresessionBinding(), ("victim@example.test",)),
        )
    assert found is not None
    assert found.user_id == user


@pytest.mark.sec("APR-T-68")
@pytest.mark.parametrize("op", ["session_set_reauth", "session_revoke", "session_revoke_all"])
def test_switching_gucs_to_another_user_mid_request_yields_denied(
    db: Db, minter: Minter, op: str
) -> None:
    alice, _ = add_user(db)
    bob, _ = add_user(db)
    ctx_a, _ = _session_for(db, minter, alice)
    ctx_b, _ = _session_for(db, minter, bob)
    with db.factory("app_api")() as s, s.begin():
        set_principal_gucs(s, ctx_a)
        if op == "session_revoke_all":
            reauth = repo.session_set_reauth(s, minter.mint("session_set_reauth", ctx_a))
            assert reauth is not None
            ctx_a = replace(ctx_a, reauth_at=reauth)
        set_principal_gucs(s, ctx_b)  # injected SQL switches the GUCs
        if op == "session_set_reauth":
            out: object = repo.session_set_reauth(s, minter.mint(op, ctx_a))
            assert out is None
        elif op == "session_revoke":
            assert (
                repo.session_revoke(
                    s, ctx_a.session_id, minter.mint(op, ctx_a, (str(ctx_a.session_id),))
                )
                == "denied"
            )
        else:
            assert repo.session_revoke_all(s, False, minter.mint(op, ctx_a)) == "denied"
    assert db.run(
        "postgres", "SELECT count(*) FROM public.sessions WHERE revoked_at IS NOT NULL"
    ) == [(0,)]


@pytest.mark.sec("APR-T-70")
def test_load_context_sets_gucs_before_touch_in_one_transaction(db: Db, minter: Minter) -> None:
    user, _ = add_user(db)
    _, token_hash = _session_for(db, minter, user)
    calls: list[str] = []
    with db.factory("app_api")() as s, s.begin():
        original = s.execute

        def spy(statement, *a, **k):  # type: ignore[no-untyped-def]
            calls.append(str(statement).split("(")[0].strip())
            return original(statement, *a, **k)

        s.execute = spy  # type: ignore[method-assign]
        ctx = load_context(s, token_hash, minter)
    assert ctx is not None
    assert ctx.user_id == user
    order = [c for c in calls if "session_lookup" in c or "set_config" in c or "session_touch" in c]
    assert [
        ("lookup" if "lookup" in c else "guc" if "set_config" in c else "touch") for c in order
    ] == ["lookup", "guc", "guc", "touch"]


@pytest.mark.sec("APR-T-70")
def test_touch_before_gucs_is_denied(db: Db, minter: Minter) -> None:
    user, _ = add_user(db)
    ctx, _ = _session_for(db, minter, user)
    with db.factory("app_api")() as s, s.begin():
        assert repo.session_touch(s, minter.mint("session_touch", ctx)) == "denied"


@pytest.mark.sec("SEC-DB-05")
@pytest.mark.parametrize(
    "sql",
    [
        "SELECT password_hash FROM public.users",
        "SELECT token_hash FROM public.sessions",
        "SELECT token_hash FROM public.one_time_tokens",
        "SELECT * FROM public.registration_invites",
        "SELECT * FROM public.gate_keys",
        "SELECT * FROM public.rate_limit_buckets",
        "INSERT INTO public.users (id, email, email_normalized, password_hash, audit_principal_id) "
        "VALUES (gen_random_uuid(), 'a@b.cd', 'a@b.cd', '$argon2id$', gen_random_uuid())",
        "INSERT INTO public.sessions (id, user_id, token_hash, idle_expires_at, "
        "absolute_expires_at) "
        "VALUES (gen_random_uuid(), gen_random_uuid(), '\\x00', now(), now())",
        "UPDATE public.sessions SET reauth_at = now()",
        "INSERT INTO public.one_time_tokens (id, user_id, purpose, token_hash, expires_at) "
        "VALUES (gen_random_uuid(), gen_random_uuid(), 'verify_email', '\\x00', now())",
        "UPDATE public.users SET email_verified_at = now()",
        "UPDATE public.users SET role = 'admin'",
        "DELETE FROM public.rate_limit_buckets",
    ],
)
@pytest.mark.parametrize("role", ["app_api", "app_worker"])
def test_raw_app_roles_cannot_touch_identity_secrets(db: Db, role: str, sql: str) -> None:
    with pytest.raises((ProgrammingError, DBAPIError)):
        db.run(role, sql)


@pytest.mark.sec("SEC-DB-06")
def test_profile_revision_is_the_only_users_update_for_app_api(db: Db) -> None:
    user, _ = add_user(db)
    with db.conn("app_api") as conn, conn.begin():
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user)})
        conn.execute(text("UPDATE public.users SET profile_revision = profile_revision + 1"))
    assert db.run("postgres", "SELECT profile_revision FROM public.users") == [(1,)]


@pytest.mark.sec("SEC-DB-25")
def test_rate_limit_hit_rejects_unknown_scope_and_old_window(db: Db) -> None:
    with pytest.raises(DBAPIError):
        db.run(
            "app_api",
            "SELECT public.rate_limit_hit('made_up', :k, date_trunc('hour', now()), "
            "interval '1 hour')",
            k=secrets.token_bytes(32),
        )
    with pytest.raises(DBAPIError):
        db.run(
            "app_api",
            "SELECT public.rate_limit_hit('auth_login_email', :k, now() - interval '2 hours', "
            "interval '1 hour')",
            k=secrets.token_bytes(32),
        )
    with pytest.raises(DBAPIError):
        db.run(
            "postgres",
            "INSERT INTO public.rate_limit_buckets VALUES ('nope', :k, now(), 1)",
            k=secrets.token_bytes(32),
        )


@pytest.mark.sec("SEC-DB-20")
def test_email_recipient_lookup_is_worker_only_and_minimal(db: Db) -> None:
    add_user(db, email="r@example.test")
    rows = db.run("app_worker", "SELECT * FROM public.email_recipient_lookup('r@example.test')")
    assert len(rows) == 1
    assert len(rows[0]) == 4
    assert db.run("app_worker", "SELECT * FROM public.email_recipient_lookup('none@x.test')") == []
    with pytest.raises(ProgrammingError):
        db.run("app_api", "SELECT * FROM public.email_recipient_lookup('r@example.test')")


def test_worker_purges_run_and_api_cannot(db: Db) -> None:
    assert len(db.run("app_worker", "SELECT * FROM public.purge_expired_auth()")) == 1
    assert db.run("app_worker", "SELECT public.rate_limit_purge()") == [(0,)]
    with pytest.raises(ProgrammingError):
        db.run("app_api", "SELECT * FROM public.purge_expired_auth()")


@pytest.mark.sec("SEC-DB-14")
def test_session_revoke_all_has_no_target_parameter(db: Db) -> None:
    rows = db.run(
        "postgres",
        "SELECT pg_get_function_identity_arguments("
        "'public.session_revoke_all(boolean, ctx_proof)'::regprocedure)",
    )
    assert "uuid" not in rows[0][0]


def test_users_guard_refuses_self_promotion_even_for_identity_paths(db: Db) -> None:
    user, _ = add_user(db)
    with pytest.raises(DBAPIError):
        db.run("postgres", "SET ROLE identity_owner; UPDATE public.users SET role = 'admin'")
    assert db.run("postgres", "SELECT role FROM public.users WHERE id = :u", u=user) == [("user",)]
