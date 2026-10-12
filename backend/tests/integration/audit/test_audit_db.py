"""Audit chain in Postgres (P1-T07 acceptance 1, 4; DATABASE_SCHEMA 2.4, 6.2; SEC-DB-12).

Writes go ONLY through ``audit_append`` (app roles) and one wrapper per owner role, all calling
the ungranted core ``audit_chain_append``. Wrappers whose real callers arrive later (gate,
identity, admin, purge definers) are exercised here through test-only callers: app_migrator
``SET ROLE <owner>`` (it holds SET, not INHERIT, on the owner roles; infra/postgres/grants.sql).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import uuid
from typing import Any

import pytest
from app.audit import record, verify_chain
from app.audit.chain import ZERO_HASH
from app.platform.db import transaction
from app.platform.migrate import BACKEND_DIR
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from tests.integration.conftest import Db, add_principal

pytestmark = pytest.mark.sec("SEC-DB-12")

ARGS = "text, text, text, uuid, text, jsonb"
FUNCTIONS: dict[str, frozenset[str]] = {
    f"public.audit_append({ARGS})": frozenset({"app_api", "app_worker"}),
    f"public.audit_append_gate(uuid, {ARGS})": frozenset({"gate_owner"}),
    f"public.audit_append_identity(uuid, {ARGS})": frozenset({"identity_owner"}),
    f"public.audit_append_admin(uuid, {ARGS})": frozenset({"admin_owner"}),
    f"public.audit_append_purge({ARGS})": frozenset({"purge_owner"}),
    f"public.audit_append_cli({ARGS})": frozenset({"app_migrator"}),
    "public.audit_chain_append(text, text, uuid, text, text, text, uuid, text, jsonb)": frozenset(),
}
ROLES = (
    "app_api",
    "app_worker",
    "app_migrator",
    "gate_owner",
    "identity_owner",
    "admin_owner",
    "purge_owner",
    "limiter_owner",
)
AUDIT_TABLES = ("audit_events", "audit_chain_heads", "audit_principals")


def _sqlstate(exc: BaseException) -> str | None:
    orig = getattr(exc, "orig", None)
    return getattr(orig, "sqlstate", None)


def _set_user(conn: Connection, user_id: uuid.UUID) -> None:
    conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user_id)})


def _append(conn: Connection, fn: str, *args: Any, details: dict[str, Any] | None = None) -> Any:
    placeholders = ", ".join(f":a{i}" for i in range(len(args)))
    params = {f"a{i}": a for i, a in enumerate(args)}
    params["d"] = json.dumps(details or {})
    sql = f"SELECT public.{fn}({placeholders}{', ' if args else ''}CAST(:d AS jsonb))"
    return conn.execute(text(sql), params).scalar_one()


def _call(
    db: Db,
    role: str,
    fn: str,
    *args: Any,
    user: uuid.UUID | None = None,
    set_role: str | None = None,
    details: dict[str, Any] | None = None,
) -> Any:
    """One committed call of ``fn`` as ``role`` (optionally SET ROLE / app.user_id first)."""
    with db.conn(role) as conn, conn.begin():
        if set_role is not None:
            conn.exec_driver_sql(f"SET LOCAL ROLE {set_role}")
        if user is not None:
            _set_user(conn, user)
        return _append(conn, fn, *args, details=details)


def _refused(db: Db, role: str, fn: str, *args: Any, code: str = "42501", **kw: Any) -> None:
    with pytest.raises(DBAPIError) as info:
        _call(db, role, fn, *args, **kw)
    assert _sqlstate(info.value) == code


def _event_rows(db: Db, scope: str) -> list[tuple[Any, ...]]:
    return db.run(
        "app_api",
        "SELECT seq, actor_type, actor_ref, action, outcome FROM public.audit_events "
        "WHERE scope = :s ORDER BY seq",
        s=scope,
    )


# --- grants -------------------------------------------------------------------------------------


def test_function_grants_are_exact_and_no_internal_function(db: Db) -> None:
    with db.conn("app_api") as conn:
        for sig, grantees in FUNCTIONS.items():
            row = conn.execute(
                text(
                    "SELECT pg_get_userbyid(proowner), prosecdef, proconfig, "
                    "has_function_privilege('public', oid, 'EXECUTE') FROM pg_proc "
                    "WHERE oid = CAST(:f AS regprocedure)"
                ),
                {"f": sig},
            ).one()
            assert row[0] == "audit_owner", sig
            assert row[1] is True, sig
            assert row[2] == ["search_path=pg_catalog, pg_temp"], sig
            assert row[3] is False, sig
            for role in ROLES:
                can = conn.execute(
                    text("SELECT has_function_privilege(:r, CAST(:f AS regprocedure), 'EXECUTE')"),
                    {"r": role, "f": sig},
                ).scalar_one()
                assert can is (role in grantees), (sig, role)
        names = conn.execute(
            text("SELECT proname FROM pg_proc WHERE proname LIKE 'audit\\_append%' ORDER BY 1")
        ).scalars()
        assert "audit_append_internal" not in list(names)


@pytest.mark.parametrize("role", ["app_api", "app_worker"])
@pytest.mark.parametrize("table", AUDIT_TABLES)
@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO public.{t} SELECT * FROM public.{t} LIMIT 0",
        "UPDATE public.{t} SET {c} = {c}",
        "DELETE FROM public.{t}",
        "TRUNCATE public.{t}",
    ],
)
def test_app_roles_cannot_write_audit_tables(db: Db, role: str, table: str, statement: str) -> None:
    column = {"audit_events": "seq", "audit_chain_heads": "last_seq"}.get(table, "user_id")
    with db.conn(role) as conn, pytest.raises(ProgrammingError) as info, conn.begin():
        conn.exec_driver_sql(statement.format(t=table, c=column))
    assert _sqlstate(info.value) == "42501"


@pytest.mark.parametrize("role", ["app_api", "app_worker", "gate_owner"])
def test_core_is_not_callable_by_anyone_but_its_owner(db: Db, role: str) -> None:
    conn_role = "app_migrator" if role == "gate_owner" else role
    set_role = "gate_owner" if role == "gate_owner" else None
    args = ("system", "system", None, "privacy.user_deleted", "success", None, None, None)
    _refused(db, conn_role, "audit_chain_append", *args, set_role=set_role)


def test_mistaken_grant_still_cannot_change_audit_rows(db: Db) -> None:
    uid, _ = add_principal(db)
    with db.conn("app_api") as conn, conn.begin():
        _set_user(conn, uid)
        _append(conn, "audit_append", "auth.login_succeeded", "success", None, None, None)
    db.run("app_migrator", "GRANT UPDATE, DELETE ON public.audit_events TO app_api")
    for statement in (
        "UPDATE public.audit_events SET outcome = 'denied'",
        "DELETE FROM public.audit_events",
    ):
        with db.conn("app_api") as conn, pytest.raises(DBAPIError) as info, conn.begin():
            conn.exec_driver_sql(statement)
        assert _sqlstate(info.value) == "42501"


# --- audit_append (app roles) --------------------------------------------------------------------


@pytest.mark.parametrize(
    "action",
    [
        "auth.login_succeeded",
        "auth.reauth_succeeded",
        "privacy.export",
        "profile.updated",
        "job.report_created",
    ],
)
def test_api_allowlist_writes_into_the_users_own_scope(db: Db, action: str) -> None:
    uid, principal = add_principal(db)
    with db.conn("app_api") as conn, conn.begin():
        _set_user(conn, uid)
        _append(conn, "audit_append", action, "success", None, None, None)
    rows = _event_rows(db, f"u:{principal}")
    assert rows == [(1, "user", principal, action, "success")]


@pytest.mark.parametrize(
    "action",
    [
        "approval.created",
        "approval.consumed",
        "application.applied_confirmed",
        "application.transitioned",
        "privacy.deletion_requested",
        "privacy.user_deleted",
        "auth.registered",
        "auth.password_reset",
        "auth.password_changed",
        "auth.email_verified",
        "auth.logout",
        "auth.session_created",
        "auth.session_revoked",
        "admin.source_disabled",
        "worker.email_sent",
        "auth.login_failed",
    ],
)
def test_api_refused_actions(db: Db, action: str) -> None:
    uid, _ = add_principal(db)
    _refused(db, "app_api", "audit_append", action, "success", None, None, None, user=uid)


def test_worker_allowlist_and_actor(db: Db) -> None:
    uid, principal = add_principal(db)
    with db.conn("app_worker") as conn, conn.begin():
        _set_user(conn, uid)
        _append(conn, "audit_append", "worker.email_sent", "success", None, None, None)
        _append(conn, "audit_append", "worker.job_dead", "error", None, None, "job_dead")
    assert [r[1:4] for r in _event_rows(db, f"u:{principal}")] == [
        ("worker", None, "worker.email_sent"),
        ("worker", None, "worker.job_dead"),
    ]
    for action in ("auth.login_succeeded", "profile.updated", "privacy.user_deleted"):
        _refused(db, "app_worker", "audit_append", action, "success", None, None, None, user=uid)


@pytest.mark.parametrize("role", ["app_api", "app_worker"])
def test_audit_append_raises_without_user_context(db: Db, role: str) -> None:
    action = "auth.login_succeeded" if role == "app_api" else "worker.email_sent"
    _refused(db, role, "audit_append", action, "success", None, None, None)
    # a user without an audit principal
    _refused(db, role, "audit_append", action, "success", None, None, None, user=uuid.uuid4())
    assert db.run("app_api", "SELECT count(*) FROM public.audit_events") == [(0,)]


def test_app_roles_can_never_write_the_system_chain(db: Db) -> None:
    uid, _ = add_principal(db)
    with db.conn("app_api") as conn, conn.begin():
        _set_user(conn, uid)
        _append(conn, "audit_append", "profile.updated", "success", None, None, None)
    scopes = {r[0] for r in db.run("app_api", "SELECT scope FROM public.audit_chain_heads")}
    assert "system" not in scopes


@pytest.mark.parametrize(
    "details",
    [
        {"hash_prefix": "free text here"},
        {"hash_prefix": "victim@example.invalid"},
        {"unknown_key": "x"},
        {"count": 1.5},
        {"count": None},
        {"nested": {"a": 1}},
    ],
)
def test_details_reject_free_text_and_unknown_keys(db: Db, details: dict[str, Any]) -> None:
    uid, _ = add_principal(db)
    args = ("profile.updated", "success", None, None, None)
    _refused(db, "app_api", "audit_append", *args, user=uid, details=details, code="22023")


# --- per-owner wrappers (test-only callers) -------------------------------------------------------

WRAPPERS: list[tuple[str, str, str, str, str, str]] = [
    # (function, executing role, allowed action, refused action, scope kind, actor_type)
    ("audit_append_gate", "gate_owner", "approval.consumed", "auth.logout", "user", "user"),
    (
        "audit_append_gate",
        "gate_owner",
        "application.transitioned",
        "privacy.user_deleted",
        "user",
        "user",
    ),
    ("audit_append_identity", "identity_owner", "auth.logout", "approval.created", "user", "user"),
    (
        "audit_append_identity",
        "identity_owner",
        "privacy.deletion_requested",
        "auth.login_succeeded",
        "user",
        "user",
    ),
    (
        "audit_append_admin",
        "admin_owner",
        "admin.source_disabled",
        "approval.consumed",
        "user",
        "admin",
    ),
    (
        "audit_append_purge",
        "purge_owner",
        "privacy.user_deleted",
        "auth.logout",
        "system",
        "system",
    ),
    (
        "audit_append_cli",
        "app_migrator",
        "admin.job_taken_down",
        "approval.consumed",
        "system",
        "admin",
    ),
    (
        "audit_append_cli",
        "app_migrator",
        "privacy.user_deleted",
        "auth.login_succeeded",
        "system",
        "admin",
    ),
]


def _wrapper_call(
    conn: Connection, fn: str, role: str, scope_kind: str, uid: uuid.UUID, action: str
) -> Any:
    if role != "app_migrator":
        conn.exec_driver_sql(f"SET LOCAL ROLE {role}")
    if scope_kind == "user":
        return _append(conn, fn, uid, action, "success", "approval", uuid.uuid4(), None)
    return _append(conn, fn, action, "success", None, None, None)


@pytest.mark.parametrize(("fn", "role", "ok", "refused", "scope_kind", "actor"), WRAPPERS)
def test_wrapper_allowlist_and_fixed_scope(
    db: Db, fn: str, role: str, ok: str, refused: str, scope_kind: str, actor: str
) -> None:
    uid, principal = add_principal(db)
    with db.conn("app_migrator") as conn, conn.begin():
        _wrapper_call(conn, fn, role, scope_kind, uid, ok)
    scope = f"u:{principal}" if scope_kind == "user" else "system"
    rows = _event_rows(db, scope)
    assert [(r[1], r[3]) for r in rows] == [(actor, ok)]
    if scope_kind == "user":
        assert rows[0][2] == principal
    with db.conn("app_migrator") as conn, pytest.raises(DBAPIError) as info, conn.begin():
        _wrapper_call(conn, fn, role, scope_kind, uid, refused)
    assert _sqlstate(info.value) == "42501"


@pytest.mark.parametrize("fn", ["audit_append_gate", "audit_append_identity", "audit_append_admin"])
def test_user_wrappers_refuse_null_or_unknown_user(db: Db, fn: str) -> None:
    role = {"audit_append_gate": "gate_owner", "audit_append_identity": "identity_owner"}.get(
        fn, "admin_owner"
    )
    action = {"audit_append_gate": "approval.consumed", "audit_append_identity": "auth.logout"}.get(
        fn, "admin.source_disabled"
    )
    for user in (None, uuid.uuid4()):
        _refused(db, "app_migrator", fn, user, action, "success", None, None, None, set_role=role)


@pytest.mark.parametrize(
    ("role", "fn"),
    [
        ("gate_owner", "audit_append_identity"),
        ("identity_owner", "audit_append_gate"),
        ("admin_owner", "audit_append_purge"),
        ("purge_owner", "audit_append_cli"),
        ("limiter_owner", "audit_append"),
    ],
)
def test_owner_roles_cannot_call_each_others_wrappers(db: Db, role: str, fn: str) -> None:
    uid, _ = add_principal(db)
    if fn in ("audit_append_identity", "audit_append_gate"):
        args: tuple[Any, ...] = (uid, "auth.logout", "success", None, None, None)
    else:
        args = ("privacy.user_deleted", "success", None, None, None)
    _refused(db, "app_migrator", fn, *args, set_role=role)


def test_app_roles_cannot_call_any_wrapper(db: Db) -> None:
    uid, _ = add_principal(db)
    for role in ("app_api", "app_worker"):
        for fn in ("audit_append_gate", "audit_append_identity", "audit_append_admin"):
            _refused(db, role, fn, uid, "auth.logout", "success", None, None, None)
        for fn in ("audit_append_purge", "audit_append_cli"):
            _refused(db, role, fn, "privacy.user_deleted", "success", None, None, None)


# --- chain integrity (acceptance 4) ---------------------------------------------------------------


def _record_n(db: Db, uid: uuid.UUID, n: int, role: str = "app_api") -> None:
    factory = db.factory(role)
    for i in range(n):
        with transaction(factory, user_id=uid) as session:
            record(session, "profile.updated", subject_type="profile", details={"count": i})


def test_record_and_verify_chain(db: Db) -> None:
    uid, principal = add_principal(db)
    _record_n(db, uid, 5)
    with db.conn("app_api") as conn:
        result = verify_chain(conn, f"u:{principal}")
        assert result.ok, result
        assert result.checked == 5
        first = conn.execute(
            text("SELECT prev_hash FROM public.audit_events WHERE scope = :s AND seq = 1"),
            {"s": f"u:{principal}"},
        ).scalar_one()
        assert bytes(first) == ZERO_HASH


def test_rolled_back_append_leaves_no_gap(db: Db) -> None:
    uid, principal = add_principal(db)
    _record_n(db, uid, 1)
    factory = db.factory("app_api")

    def append_then_fail() -> None:
        with transaction(factory, user_id=uid) as session:
            record(session, "profile.updated")
            raise RuntimeError("abort")

    with pytest.raises(RuntimeError):
        append_then_fail()
    _record_n(db, uid, 1)
    assert [r[0] for r in _event_rows(db, f"u:{principal}")] == [1, 2]
    with db.conn("app_api") as conn:
        assert verify_chain(conn, f"u:{principal}").ok


def test_superuser_tamper_is_detected(db: Db) -> None:
    uid, principal = add_principal(db)
    _record_n(db, uid, 4)
    scope = f"u:{principal}"
    db.admin(
        "ALTER TABLE public.audit_events DISABLE TRIGGER audit_events_immutable",
        f"UPDATE public.audit_events SET details = '{{\"count\": 99}}' "
        f"WHERE scope = '{scope}' AND seq = 2",
        "ALTER TABLE public.audit_events ENABLE ALWAYS TRIGGER audit_events_immutable",
    )
    with db.conn("app_api") as conn:
        result = verify_chain(conn, scope)
    assert not result.ok
    assert result.first_bad_seq == 2
    assert result.reason == "hash_mismatch"


def test_deleted_middle_row_is_detected(db: Db) -> None:
    uid, principal = add_principal(db)
    _record_n(db, uid, 4)
    scope = f"u:{principal}"
    db.admin(
        "ALTER TABLE public.audit_events DISABLE TRIGGER audit_events_immutable",
        f"DELETE FROM public.audit_events WHERE scope = '{scope}' AND seq = 3",
        "ALTER TABLE public.audit_events ENABLE ALWAYS TRIGGER audit_events_immutable",
    )
    with db.conn("app_api") as conn:
        result = verify_chain(conn, scope)
    assert (result.ok, result.first_bad_seq, result.reason) == (False, 4, "seq_gap")


def test_head_guard_refuses_jumps_and_deletes_even_for_the_superuser(db: Db) -> None:
    uid, principal = add_principal(db)
    _record_n(db, uid, 2)
    scope = f"u:{principal}"
    for statement in (
        f"UPDATE public.audit_chain_heads SET last_seq = 1 WHERE scope = '{scope}'",
        f"UPDATE public.audit_chain_heads SET last_seq = 5 WHERE scope = '{scope}'",
        f"DELETE FROM public.audit_chain_heads WHERE scope = '{scope}'",
    ):
        with pytest.raises(Exception, match="audit_chain_heads"):
            db.admin(statement)


def test_concurrent_appends_in_one_scope_serialize_without_gaps(db: Db) -> None:
    uid, principal = add_principal(db)
    factory = db.factory("app_api", pool_size=4)
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            for _ in range(10):
                with transaction(factory, user_id=uid) as session:
                    record(session, "profile.updated")
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert errors == []
    assert [r[0] for r in _event_rows(db, f"u:{principal}")] == list(range(1, 41))
    with db.conn("app_worker") as conn:
        assert verify_chain(conn, f"u:{principal}").ok


def test_record_validates_details_before_sql(db: Db) -> None:
    uid, _ = add_principal(db)
    factory = db.factory("app_api")
    with pytest.raises(ValueError, match="details"), transaction(factory, user_id=uid) as session:
        record(session, "profile.updated", details={"note": "free text"})


def _verify_cli(db: Db, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.update({"APP_ENV": "test", "DATABASE_URL": db.url("app_api")})
    return subprocess.run(  # noqa: S603 - fixed argv, test-controlled
        [sys.executable, "-m", "app.audit", "verify", *args],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_verify_cli_exit_codes(db: Db) -> None:
    uid, principal = add_principal(db)
    _record_n(db, uid, 3)
    ok = _verify_cli(db)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "audit.verify_ok" in ok.stdout
    scope = f"u:{principal}"
    db.admin(
        "ALTER TABLE public.audit_events DISABLE TRIGGER audit_events_immutable",
        f"UPDATE public.audit_events SET outcome = 'denied' WHERE scope = '{scope}' AND seq = 1",
        "ALTER TABLE public.audit_events ENABLE ALWAYS TRIGGER audit_events_immutable",
    )
    bad = _verify_cli(db, "--scope", scope)
    assert bad.returncode == 1
    assert "audit.verify_failed" in bad.stdout
    assert "postgresql" not in bad.stdout + bad.stderr  # never echoes the URL
