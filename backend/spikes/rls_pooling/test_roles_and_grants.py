"""T06 acceptance (4) ownership/bypass and audit grants, (6) pre-auth definers, (7) users_guard,
(8) role hygiene and TRUNCATE. Assertions connect as app_api / app_worker (catalog reads and
deliberate-mistake setup as app_migrator in a private scratch DB).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError
from tests.conftest import DbCluster
from tests.migrations.conftest import connect
from tests.migrations.schema_assertions import (
    ALL_PROJECT_ROLES,
    APP_ROLES,
    has_table_privilege,
    memberships_of,
    non_always_triggers,
    parameter_acl_grantees,
    role_attributes,
)

from spikes.rls_pooling import ctxproof_ref as ref
from spikes.rls_pooling.conftest import SpikeDb

SPIKE_TABLES = (
    "public.users",
    "public.sessions",
    "public.one_time_tokens",
    "public.notes",
    "public.audit_events",
    "public.gate_keys",
)
SECRET_COLUMNS = {
    "public.users": "password_hash",
    "public.sessions": "token_hash",
    "public.one_time_tokens": "token_hash",
}


def _sqlstate(exc: pytest.ExceptionInfo[DBAPIError]) -> str | None:
    return getattr(exc.value.orig, "sqlstate", None)


def has_column_privilege_any(conn: Connection, role: str, table: str, column: str) -> bool:
    """Any of SELECT/INSERT/UPDATE/REFERENCES on the column (table- or column-level grant)."""
    return bool(
        conn.execute(
            text(
                "SELECT bool_or(has_column_privilege(:r, :t, :c, p)) FROM unnest("
                "ARRAY['SELECT', 'INSERT', 'UPDATE', 'REFERENCES']) AS p"
            ),
            {"r": role, "t": table, "c": column},
        ).scalar_one()
    )


def _as_user(conn: Connection, user_id: uuid.UUID) -> None:
    conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user_id)})


@pytest.fixture(params=APP_ROLES)
def app_role(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture
def app_conn(db_cluster: DbCluster, spike_db: SpikeDb, app_role: str) -> Iterator[Connection]:
    with connect(db_cluster, app_role, spike_db.name) as conn:
        yield conn


@pytest.fixture
def api(db_cluster: DbCluster, spike_db: SpikeDb) -> Iterator[Connection]:
    with connect(db_cluster, "app_api", spike_db.name) as conn:
        yield conn


# --- (4) app roles own nothing and cannot bypass RLS -------------------------------------------


@pytest.mark.sec("SEC-DB-01")
def test_app_roles_own_no_relation_or_function(app_conn: Connection) -> None:
    owned = app_conn.execute(
        text(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname IN ('public', 'ext') "
            "AND pg_get_userbyid(c.relowner) IN ('app_api', 'app_worker')"
        )
    ).scalar_one()
    funcs = app_conn.execute(
        text(
            "SELECT count(*) FROM pg_proc WHERE pg_get_userbyid(proowner) "
            "IN ('app_api', 'app_worker')"
        )
    ).scalar_one()
    assert (owned, funcs) == (0, 0)
    for table in SPIKE_TABLES:
        assert (
            app_conn.execute(
                text(
                    "SELECT pg_get_userbyid(relowner) FROM pg_class "
                    "WHERE oid = CAST(:t AS regclass)"
                ),
                {"t": table},
            ).scalar_one()
            == "app_migrator"
        )


@pytest.mark.sec("SEC-DB-01")
@pytest.mark.parametrize(
    "statement",
    [
        "ALTER TABLE public.notes DISABLE ROW LEVEL SECURITY",
        "ALTER TABLE public.notes NO FORCE ROW LEVEL SECURITY",
        "DROP POLICY notes_user_isolation ON public.notes",
        "CREATE POLICY open_all ON public.notes USING (true)",
        "SET ROLE app_migrator",
        "SET ROLE identity_owner",
        "SET SESSION AUTHORIZATION app_migrator",
    ],
)
def test_app_roles_cannot_disable_or_escape_rls(app_conn: Connection, statement: str) -> None:
    with pytest.raises(DBAPIError) as exc:
        app_conn.exec_driver_sql(statement)
    assert _sqlstate(exc) in ("42501", "42P01")  # insufficient privilege (or not owner)


@pytest.mark.sec("SEC-DB-01")
def test_row_security_off_raises_instead_of_bypassing(app_conn: Connection) -> None:
    app_conn.exec_driver_sql("SET row_security = off")
    with pytest.raises(DBAPIError) as exc:
        app_conn.exec_driver_sql("SELECT count(*) FROM public.notes")
    assert _sqlstate(exc) == "42501"  # "query would be affected by row-level security policy"


@pytest.mark.sec("SEC-DB-12")
def test_audit_table_has_no_direct_writes_for_app_roles(
    app_conn: Connection, app_role: str, spike_db: SpikeDb
) -> None:
    for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
        assert not has_table_privilege(app_conn, app_role, "public.audit_events", privilege)
    assert has_table_privilege(app_conn, app_role, "public.audit_events", "SELECT")
    app_conn.rollback()  # end the catalog reads' autobegun transaction
    with app_conn.begin():
        _as_user(app_conn, spike_db.users[1].id)
        with pytest.raises(DBAPIError) as exc:
            app_conn.exec_driver_sql(
                "INSERT INTO public.audit_events (scope_user, action) VALUES (NULL, 'x')"
            )
        assert _sqlstate(exc) == "42501"


@pytest.mark.sec("SEC-DB-12")
def test_audit_writes_go_through_the_definers_only(
    db_cluster: DbCluster, fresh_spike_db: SpikeDb, app_role: str
) -> None:
    user = fresh_spike_db.users[2]
    with connect(db_cluster, app_role, fresh_spike_db.name) as conn:
        with conn.begin():  # no context: audit_append raises (6.2)
            with pytest.raises(DBAPIError) as exc:
                conn.exec_driver_sql("SELECT public.audit_append('spike.probe')")
            assert _sqlstate(exc) == "42501"
        with conn.begin():
            _as_user(conn, user.id)
            conn.exec_driver_sql("SELECT public.audit_append('spike.probe')")
        with conn.begin():  # outside the allowlist; approval.* never
            _as_user(conn, user.id)
            with pytest.raises(DBAPIError) as exc:
                conn.exec_driver_sql("SELECT public.audit_append('approval.created')")
            assert _sqlstate(exc) == "42501"
        with conn.begin():  # per-owner wrapper: identity_owner only
            _as_user(conn, user.id)
            with pytest.raises(DBAPIError) as exc:
                conn.execute(
                    text("SELECT public.audit_append_identity(:u, 'auth.logout')"), {"u": user.id}
                )
            assert _sqlstate(exc) == "42501"
        with conn.begin():
            rows = conn.execute(text("SELECT scope_user, action FROM public.audit_events")).all()
        assert [tuple(r) for r in rows] == [(user.id, "spike.probe")]


# --- (6) pre-auth lookups through narrow definers, no SELECT on secret columns ------------------


@pytest.mark.sec("SEC-DB-05")
@pytest.mark.parametrize(("table", "column"), sorted(SECRET_COLUMNS.items()))
def test_app_roles_cannot_read_secret_columns(
    app_conn: Connection, app_role: str, spike_db: SpikeDb, table: str, column: str
) -> None:
    assert not has_column_privilege_any(app_conn, app_role, table, column)
    app_conn.rollback()
    with app_conn.begin():
        _as_user(app_conn, spike_db.users[1].id)
        with pytest.raises(DBAPIError) as exc:
            app_conn.exec_driver_sql(f"SELECT {column} FROM {table}")
        assert _sqlstate(exc) == "42501"
    with app_conn.begin(), pytest.raises(DBAPIError) as exc:
        app_conn.exec_driver_sql(f"SELECT * FROM {table}")
    assert _sqlstate(exc) == "42501"


@pytest.mark.sec("SEC-DB-05")
def test_session_lookup_works_without_context(api: Connection, spike_db: SpikeDb) -> None:
    user = spike_db.users[3]
    with api.begin():
        assert api.execute(text("SELECT current_setting('app.user_id', true)")).scalar() in (
            None,
            "",
        )
        row = api.execute(
            text("SELECT * FROM public.session_lookup(:h)"), {"h": user.session_token_hash}
        ).one()
        assert (row.o_session_id, row.o_user_id, row.o_role) == (
            user.session_id,
            user.id,
            user.role,
        )
        assert set(row._mapping) == {
            "o_session_id",
            "o_user_id",
            "o_role",
            "o_status",
            "o_email_verified",
            "o_reauth_at",
        }  # no token hash, no password hash
        assert (
            api.execute(
                text("SELECT count(*) FROM public.session_lookup(:h)"), {"h": b"\x00" * 32}
            ).scalar_one()
            == 0
        )


@pytest.mark.sec("SEC-DB-05")
def test_token_verify_works_without_context(api: Connection, spike_db: SpikeDb) -> None:
    user = spike_db.users[4]
    with api.begin():
        check = text("SELECT public.token_verify(:p, :h)")
        assert api.execute(check, {"p": "verify_email", "h": user.verify_token_hash}).scalar()
        assert not api.execute(check, {"p": "reset_password", "h": user.verify_token_hash}).scalar()
        assert not api.execute(check, {"p": "verify_email", "h": b"\x01" * 32}).scalar()


@pytest.mark.sec("SEC-DB-05")
def test_auth_lookup_user_needs_a_valid_presession_proof(
    api: Connection, spike_db: SpikeDb
) -> None:
    user = spike_db.users[5]
    key_id, key = 1, spike_db.keys[1]
    exp = int(time.time()) + 60
    good = ref.mint(
        key, key_id=key_id, op="auth_lookup_user", exp_s=exp, subject=(user.email_normalized,)
    )
    wrong_subject = ref.mint(
        key, key_id=key_id, op="auth_lookup_user", exp_s=exp, subject=("other@example.test",)
    )
    lookup = text(
        "SELECT * FROM public.auth_lookup_user(:e, ROW(:k, to_timestamp(:x), :m)::public.ctx_proof)"
    )
    with api.begin():
        rows = api.execute(
            lookup, {"e": user.email_normalized, "k": key_id, "x": exp, "m": good.mac}
        ).all()
        assert [(r.o_user_id, r.o_password_hash) for r in rows] == [(user.id, user.password_hash)]
        for proof in (wrong_subject,):
            assert (
                api.execute(
                    lookup, {"e": user.email_normalized, "k": key_id, "x": exp, "m": proof.mac}
                ).all()
                == []
            )
        assert (
            api.execute(
                text("SELECT * FROM public.auth_lookup_user(:e, NULL)"),
                {"e": user.email_normalized},
            ).all()
            == []
        )


@pytest.mark.sec("SEC-DB-05")
def test_worker_cannot_execute_api_lookups(db_cluster: DbCluster, spike_db: SpikeDb) -> None:
    with connect(db_cluster, "app_worker", spike_db.name) as conn:
        for call in (
            "SELECT * FROM public.session_lookup('\\x00'::bytea)",
            "SELECT public.token_verify('verify_email', '\\x00'::bytea)",
        ):
            with conn.begin(), pytest.raises(DBAPIError) as exc:
                conn.exec_driver_sql(call)
            assert _sqlstate(exc) == "42501"


# --- (7) column grants plus users_guard ------------------------------------------------------


@pytest.mark.sec("SEC-DB-06")
@pytest.mark.parametrize(
    "assignment",
    ["role = 'admin'", "email_verified_at = now()", "status = 'active'", "email = 'x@y.test'"],
)
def test_app_api_cannot_update_protected_user_columns(
    api: Connection, spike_db: SpikeDb, assignment: str
) -> None:
    user = spike_db.users[6]
    with api.begin():
        _as_user(api, user.id)
        with pytest.raises(DBAPIError) as exc:
            api.exec_driver_sql(f"UPDATE public.users SET {assignment}")
        assert _sqlstate(exc) == "42501"


@pytest.mark.sec("SEC-DB-06")
def test_app_api_may_update_profile_revision_only(api: Connection, spike_db: SpikeDb) -> None:
    user = spike_db.users[6]
    with api.begin():
        _as_user(api, user.id)
        result = api.exec_driver_sql(
            "UPDATE public.users SET profile_revision = profile_revision + 1, updated_at = now()"
        )
        assert result.rowcount == 1
        api.rollback()


@pytest.mark.sec("SEC-DB-06")
def test_app_api_cannot_insert_users_or_sessions(api: Connection, spike_db: SpikeDb) -> None:
    uid = uuid.uuid4()
    for statement in (
        "INSERT INTO public.users (id, email, email_normalized, password_hash) "
        f"VALUES ('{uid}', 'n@x.test', 'n@x.test', 'h')",
        "INSERT INTO public.sessions (id, user_id, token_hash, idle_expires_at, "
        f"absolute_expires_at) VALUES ('{uuid.uuid4()}', '{uid}', '\\x00', now(), now())",
        "UPDATE public.sessions SET reauth_at = now()",
    ):
        with api.begin():
            _as_user(api, uid)
            with pytest.raises(DBAPIError) as exc:
                api.exec_driver_sql(statement)
            assert _sqlstate(exc) == "42501"


@pytest.mark.sec("SEC-DB-06")
@pytest.mark.parametrize(
    "assignment", ["role = 'admin'", "email_verified_at = now()", "status = 'suspended'"]
)
def test_users_guard_stops_a_mistakenly_granted_update(
    db_cluster: DbCluster, fresh_spike_db: SpikeDb, assignment: str
) -> None:
    user = fresh_spike_db.users[7]
    with connect(db_cluster, "app_migrator", fresh_spike_db.name) as mig, mig.begin():
        mig.exec_driver_sql("GRANT UPDATE ON public.users TO app_api")  # the mistake
    with connect(db_cluster, "app_api", fresh_spike_db.name) as conn, conn.begin():
        _as_user(conn, user.id)
        with pytest.raises(DBAPIError) as exc:
            conn.exec_driver_sql(f"UPDATE public.users SET {assignment}")
        assert _sqlstate(exc) == "42501"
        assert "users_guard" in str(exc.value.orig)


@pytest.mark.sec("SEC-DB-06")
def test_users_guard_role_change_only_by_migrator(
    db_cluster: DbCluster, fresh_spike_db: SpikeDb
) -> None:
    user = fresh_spike_db.users[8]
    with connect(db_cluster, "app_migrator", fresh_spike_db.name) as mig, mig.begin():
        _as_user(mig, user.id)
        mig.exec_driver_sql("SET LOCAL ROLE identity_owner")  # SET-only membership
        with pytest.raises(DBAPIError) as exc:
            mig.exec_driver_sql("UPDATE public.users SET role = 'admin'")
        assert "users_guard" in str(exc.value.orig)
    with connect(db_cluster, "app_migrator", fresh_spike_db.name) as mig, mig.begin():
        _as_user(mig, user.id)
        assert mig.exec_driver_sql("UPDATE public.users SET role = 'admin'").rowcount == 1


# --- (8) role hygiene, ENABLE ALWAYS, TRUNCATE ---------------------------------------------------


@pytest.mark.sec("SEC-DB-10")
def test_role_hygiene_and_triggers_always(app_conn: Connection) -> None:
    for role in ALL_PROJECT_ROLES:
        attrs = role_attributes(app_conn, role)
        assert not attrs.superuser
        assert not attrs.bypassrls
        assert not [m for m in memberships_of(app_conn, role) if m.role.startswith("pg_")]
    for role in APP_ROLES:
        assert memberships_of(app_conn, role) == []
    assert not [
        r
        for r in parameter_acl_grantees(app_conn)
        if any(p + "=" in r[1] for p in ALL_PROJECT_ROLES)
    ]
    assert non_always_triggers(app_conn) == []
    spike_triggers = app_conn.execute(
        text(
            "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "WHERE NOT t.tgisinternal AND c.relnamespace = 'public'::regnamespace"
        )
    ).scalar_one()
    assert spike_triggers >= len(SPIKE_TABLES) + 1  # block_truncate on each + users_guard


@pytest.mark.sec("SEC-DB-11")
@pytest.mark.parametrize("table", SPIKE_TABLES)
def test_app_roles_cannot_truncate(app_conn: Connection, app_role: str, table: str) -> None:
    assert not has_table_privilege(app_conn, app_role, table, "TRUNCATE")
    with pytest.raises(DBAPIError) as exc:
        app_conn.exec_driver_sql(f"TRUNCATE {table}")
    assert _sqlstate(exc) == "42501"


@pytest.mark.sec("SEC-DB-11")
def test_truncate_trigger_raises_after_a_mistaken_grant(
    db_cluster: DbCluster, fresh_spike_db: SpikeDb
) -> None:
    with connect(db_cluster, "app_migrator", fresh_spike_db.name) as mig, mig.begin():
        mig.exec_driver_sql("GRANT TRUNCATE ON public.notes, public.audit_events TO app_api")
    with connect(db_cluster, "app_api", fresh_spike_db.name) as conn:
        for table in ("public.notes", "public.audit_events"):
            with pytest.raises(DBAPIError) as exc:
                conn.exec_driver_sql(f"TRUNCATE {table}")
            assert _sqlstate(exc) == "42501"
            assert "TRUNCATE is not permitted" in str(exc.value.orig)
            conn.rollback()
