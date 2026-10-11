"""T06 acceptance (5): definer template (SEC-DB-03, SEC-DB-04, SEC-DB-08).

A throwaway definer ``public.spike_note_count()`` made with ``harden_definer_function``:
PUBLIC cannot execute it, it ignores a same-named relation in an earlier schema and in pg_temp,
passes the prosrc unqualified-name lint, and derives the user from app.user_id. Negative
controls: an unhardened definer IS fooled by both shadows and IS flagged by the lint, so the
tests are sensitive to the template being dropped.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from migrations.helpers import harden_definer_function_sql
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError
from tests.conftest import DbCluster
from tests.migrations.conftest import connect
from tests.migrations.schema_assertions import (
    definer_functions,
    function_info,
    has_function_privilege,
    public_can_execute,
)

from spikes.rls_pooling import definer_lint
from spikes.rls_pooling.conftest import SpikeDb

TEMPLATE_FN = "public.spike_note_count()"
SHADOW_ROWS = 999


def _sqlstate(exc: pytest.ExceptionInfo[DBAPIError]) -> str | None:
    return getattr(exc.value.orig, "sqlstate", None)


def _as_user(conn: Connection, user_id: uuid.UUID) -> None:
    conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user_id)})


@pytest.fixture
def migrator(db_cluster: DbCluster, spike_db: SpikeDb) -> Iterator[Connection]:
    with connect(db_cluster, "app_migrator", spike_db.name) as conn:
        yield conn


@pytest.mark.sec("SEC-DB-03")
def test_template_definer_catalog_properties(migrator: Connection) -> None:
    info = function_info(migrator, TEMPLATE_FN)
    assert info.owner == "limiter_owner"
    assert info.security_definer
    assert info.config == ("search_path=pg_catalog, pg_temp",)
    assert not public_can_execute(migrator, TEMPLATE_FN)
    assert has_function_privilege(migrator, "app_api", TEMPLATE_FN)
    assert not has_function_privilege(migrator, "app_worker", TEMPLATE_FN)


@pytest.mark.sec("SEC-DB-08")
def test_every_spike_definer_follows_the_template(migrator: Connection) -> None:
    definers = definer_functions(migrator)
    assert len(definers) >= 8
    for signature, owner, config in definers:
        assert config == ("search_path=pg_catalog, pg_temp",), signature
        assert owner not in ("app_migrator", "app_api", "app_worker"), signature
        assert not public_can_execute(migrator, signature), signature


@pytest.mark.sec("SEC-DB-08")
def test_prosrc_lint_is_clean_for_every_spike_function(migrator: Connection) -> None:
    findings = definer_lint.lint_database(migrator)
    assert findings == []
    assert definer_lint.linted_count(migrator) >= 10  # the lint really saw the functions


@pytest.mark.sec("SEC-DB-04")
def test_template_definer_derives_user_from_context(
    db_cluster: DbCluster, spike_db: SpikeDb
) -> None:
    user = spike_db.users[9]
    with connect(db_cluster, "app_api", spike_db.name) as api:
        with api.begin():
            assert api.exec_driver_sql(f"SELECT {TEMPLATE_FN}").scalar_one() == 0
        with api.begin():
            _as_user(api, user.id)
            assert api.exec_driver_sql(f"SELECT {TEMPLATE_FN}").scalar_one() == user.n_notes
    with (
        connect(db_cluster, "app_worker", spike_db.name) as worker,
        pytest.raises(DBAPIError) as exc,
    ):
        worker.exec_driver_sql(f"SELECT {TEMPLATE_FN}")
    assert _sqlstate(exc) == "42501"


# --- shadowing attacks (private scratch DB; deliberate mistakes) -------------------------------

UNSAFE_INHERIT = "public.spike_unsafe_inherit()"  # no SET search_path: uses the caller's path
UNSAFE_TEMP = "public.spike_unsafe_temp()"  # SET search_path = public: pg_temp searched FIRST
UNSAFE_BODY = (
    "SELECT count(*) FROM notes "
    "WHERE user_id = NULLIF(current_setting('app.user_id', true), '')::uuid"
)


def _create_unsafe_definers(mig: Connection) -> None:
    mig.exec_driver_sql(
        f"CREATE FUNCTION {UNSAFE_INHERIT} RETURNS bigint LANGUAGE sql STABLE "
        f"SECURITY DEFINER AS $${UNSAFE_BODY}$$"
    )
    mig.exec_driver_sql(
        f"CREATE FUNCTION {UNSAFE_TEMP} RETURNS bigint LANGUAGE sql STABLE "
        f"SECURITY DEFINER SET search_path = public AS $${UNSAFE_BODY}$$"
    )
    for fn in (UNSAFE_INHERIT, UNSAFE_TEMP):
        # Template ownership/grants, then the unsafe search_path restored as the owner.
        for statement in harden_definer_function_sql(fn, "limiter_owner", ["app_api"]):
            mig.exec_driver_sql(statement)
    mig.exec_driver_sql("SET LOCAL ROLE limiter_owner")
    mig.exec_driver_sql(f"ALTER FUNCTION {UNSAFE_INHERIT} RESET search_path")
    mig.exec_driver_sql(f"ALTER FUNCTION {UNSAFE_TEMP} SET search_path = public")
    mig.exec_driver_sql("RESET ROLE")


@pytest.mark.sec("SEC-DB-04")
def test_same_named_relation_in_an_earlier_schema_is_ignored(
    db_cluster: DbCluster, fresh_spike_db: SpikeDb
) -> None:
    user = fresh_spike_db.users[10]
    with connect(db_cluster, "app_migrator", fresh_spike_db.name) as mig, mig.begin():
        mig.exec_driver_sql("CREATE SCHEMA shadow")
        mig.exec_driver_sql("CREATE TABLE shadow.notes (user_id uuid)")
        mig.execute(
            text("INSERT INTO shadow.notes SELECT :u FROM generate_series(1, :n)"),
            {"u": user.id, "n": SHADOW_ROWS},
        )
        mig.exec_driver_sql("GRANT USAGE ON SCHEMA shadow TO PUBLIC")
        mig.exec_driver_sql("GRANT SELECT ON shadow.notes TO PUBLIC")
        _create_unsafe_definers(mig)
    with connect(db_cluster, "app_api", fresh_spike_db.name) as api, api.begin():
        api.exec_driver_sql("SET LOCAL search_path = shadow, public")  # attacker-chosen path
        _as_user(api, user.id)
        assert api.exec_driver_sql(f"SELECT {TEMPLATE_FN}").scalar_one() == user.n_notes
        assert api.exec_driver_sql(f"SELECT {UNSAFE_INHERIT}").scalar_one() == SHADOW_ROWS


@pytest.mark.sec("SEC-DB-08")
def test_pg_temp_relation_is_ignored_even_after_a_mistaken_temp_grant(
    db_cluster: DbCluster, fresh_spike_db: SpikeDb
) -> None:
    user = fresh_spike_db.users[11]
    with connect(db_cluster, "app_api", fresh_spike_db.name) as api, pytest.raises(DBAPIError):
        api.exec_driver_sql("CREATE TEMP TABLE notes (user_id uuid)")  # TEMP revoked (M-1)
    with connect(db_cluster, "app_migrator", fresh_spike_db.name) as mig, mig.begin():
        mig.exec_driver_sql(f'GRANT TEMPORARY ON DATABASE "{fresh_spike_db.name}" TO app_api')
        _create_unsafe_definers(mig)
    with connect(db_cluster, "app_api", fresh_spike_db.name) as api, api.begin():
        api.exec_driver_sql("CREATE TEMP TABLE notes (user_id uuid)")
        api.execute(
            text("INSERT INTO pg_temp.notes SELECT :u FROM generate_series(1, :n)"),
            {"u": user.id, "n": SHADOW_ROWS},
        )
        api.exec_driver_sql("GRANT SELECT ON pg_temp.notes TO limiter_owner")
        _as_user(api, user.id)
        assert api.exec_driver_sql(f"SELECT {TEMPLATE_FN}").scalar_one() == user.n_notes
        unsafe = api.exec_driver_sql(f"SELECT {UNSAFE_TEMP}").scalar_one()
        print(f"\n[pg_temp shadow] hardened={user.n_notes} unsafe={unsafe}")  # noqa: T201
        assert unsafe == SHADOW_ROWS


@pytest.mark.sec("SEC-DB-08")
def test_lint_flags_the_unsafe_definers(db_cluster: DbCluster, fresh_spike_db: SpikeDb) -> None:
    with connect(db_cluster, "app_migrator", fresh_spike_db.name) as mig:
        with mig.begin():
            _create_unsafe_definers(mig)
        findings = definer_lint.lint_database(mig)
    flagged = {f.function for f in findings}
    assert flagged == {"public.spike_unsafe_inherit()", "public.spike_unsafe_temp()"}
    assert {f.token for f in findings} >= {"notes", "count", "current_setting"}


@pytest.mark.parametrize(
    ("source", "tokens"),
    [
        ("SELECT pg_catalog.count(*) FROM public.notes n WHERE n.user_id = v_uid", []),
        ("SELECT count(*) FROM public.notes", ["count"]),
        ("SELECT 1 FROM notes", ["notes"]),
        ("INSERT INTO audit_events (a) VALUES (1)", ["audit_events"]),
        ("UPDATE sessions SET x = 1", ["sessions"]),
        ("DELETE FROM public.x; PERFORM helper(1)", ["helper"]),
        ("SELECT a INTO v_a FROM public.t JOIN other o ON true", ["other"]),
        ("SELECT 1 -- FROM notes\n FROM public.t WHERE s = 'FROM notes'", []),
        ("IF NOT EXISTS (SELECT 1 FROM public.t) THEN RETURN; END IF;", []),
        ("x := EXTRACT(EPOCH FROM p_exp); y := COALESCE(p_a, NULLIF(v_b, ''))", []),
        ("SELECT 1 FROM public.t FOR UPDATE", []),
        ("SELECT 1 FROM unnest(p_a)", ["unnest"]),
    ],
)
def test_lint_unit(source: str, tokens: list[str]) -> None:
    assert [f.token for f in definer_lint.lint_source("f()", source)] == tokens
