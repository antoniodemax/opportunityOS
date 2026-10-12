"""migrations/helpers.py: pure SQL shape plus real effect in a migrated scratch database
(DATABASE_SCHEMA 2.1, 2.3, 2.4; SEC-DB-08/10/11 building blocks; APR-T-67 view rule)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import Connection, RootTransaction, text
from sqlalchemy.exc import DBAPIError

from migrations import helpers
from tests.conftest import DbCluster
from tests.migrations.conftest import connect
from tests.migrations.privilege_matrix import EXPECTED_DEFINERS
from tests.migrations.schema_assertions import (
    definer_functions,
    function_info,
    has_function_privilege,
    has_schema_privilege,
    has_table_privilege,
    non_always_triggers,
    policies,
    public_can_execute,
    rls_flags,
    triggers,
    views_without_security_invoker,
)

# --- Pure (no database) ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    ["Users", "users; drop table x", "public.users--", "a b", "x" * 64, "", "1abc"],
)
def test_identifiers_are_validated(bad: str) -> None:
    with pytest.raises(helpers.HelperArgumentError):
        helpers.enable_user_rls_sql(bad)


@pytest.mark.parametrize("privilege", ["ALL", "TRUNCATE", "SELECT; DROP", "UPDATE (a;b)", "select"])
def test_privileges_are_allow_listed(privilege: str) -> None:
    with pytest.raises(helpers.HelperArgumentError):
        helpers.grant_app_roles_sql("t", api=[privilege])


def test_definer_requires_owner_role_and_known_grantees() -> None:
    with pytest.raises(helpers.HelperArgumentError):
        helpers.harden_definer_function_sql("public.f()", "app_migrator", ["app_api"])
    with pytest.raises(helpers.HelperArgumentError):
        helpers.harden_definer_function_sql("public.f()", "gate_owner", ["public"])
    with pytest.raises(helpers.HelperArgumentError):
        helpers.harden_definer_function_sql("f()", "gate_owner", ["app_api"])
    with pytest.raises(helpers.HelperArgumentError):
        helpers.harden_definer_function_sql("public.f()", "gate_owner", [])


def test_definer_template_statements() -> None:
    sql = helpers.harden_definer_function_sql("public.f(uuid)", "identity_owner", ["app_api"])
    assert sql == [
        "ALTER FUNCTION public.f(uuid) SECURITY DEFINER",
        "ALTER FUNCTION public.f(uuid) SET search_path = pg_catalog, pg_temp",
        "REVOKE ALL ON FUNCTION public.f(uuid) FROM PUBLIC",
        "GRANT EXECUTE ON FUNCTION public.f(uuid) TO app_api",
        "GRANT CREATE ON SCHEMA public TO identity_owner",
        "ALTER FUNCTION public.f(uuid) OWNER TO identity_owner",
        "REVOKE CREATE ON SCHEMA public FROM identity_owner",
    ]


def test_definer_grant_to_the_migrator_survives_the_owner_change() -> None:
    """ALTER OWNER rewrites the old owner's ACL entries, so the migrator grant comes after."""
    sql = helpers.harden_definer_function_sql("public.f()", "audit_owner", ["app_migrator"])
    assert sql[-3:] == [
        "SET LOCAL ROLE audit_owner",
        "GRANT EXECUTE ON FUNCTION public.f() TO app_migrator",
        "RESET ROLE",
    ]
    assert not any(s.startswith("GRANT EXECUTE") for s in sql[:-3])


def test_internal_definer_has_no_grantee() -> None:
    """P1-T07: the audit chain core is a definer nobody may EXECUTE (DATABASE_SCHEMA 2.4)."""
    sql = helpers.harden_internal_definer_function_sql("public.core(text)", "audit_owner")
    assert sql == [
        "ALTER FUNCTION public.core(text) SECURITY DEFINER",
        "ALTER FUNCTION public.core(text) SET search_path = pg_catalog, pg_temp",
        "REVOKE ALL ON FUNCTION public.core(text) FROM PUBLIC",
        "GRANT CREATE ON SCHEMA public TO audit_owner",
        "ALTER FUNCTION public.core(text) OWNER TO audit_owner",
        "REVOKE CREATE ON SCHEMA public FROM audit_owner",
    ]
    with pytest.raises(helpers.HelperArgumentError):
        helpers.harden_internal_definer_function_sql("public.core(text)", "app_api")


def test_owner_role_grants_are_validated() -> None:
    assert helpers.grant_owner_role_sql("t", "purge_owner", ["SELECT (id, a)", "DELETE"]) == [
        "GRANT SELECT (id, a), DELETE ON TABLE public.t TO purge_owner"
    ]
    with pytest.raises(helpers.HelperArgumentError):
        helpers.grant_owner_role_sql("t", "app_api", ["SELECT"])
    with pytest.raises(helpers.HelperArgumentError):
        helpers.grant_owner_role_sql("t", "purge_owner", ["ALL"])
    with pytest.raises(helpers.HelperArgumentError):
        helpers.grant_owner_role_sql("t", "purge_owner", [])


def test_every_trigger_helper_enables_always() -> None:
    for sql in (
        helpers.create_trigger_sql("t_x", "t", "BEFORE UPDATE", "public.fn"),
        helpers.block_truncate_sql("t"),
    ):
        assert sql[-1].startswith("ALTER TABLE public.t ENABLE ALWAYS TRIGGER ")


def test_view_helper_is_security_invoker() -> None:
    assert "WITH (security_invoker = true)" in helpers.create_view_sql("v", "SELECT 1")[0]


# --- Real effect in Postgres ---------------------------------------------------------------------


def _begin(conn: Connection) -> RootTransaction:
    """Close the autobegun read transaction left by catalog reads, then begin explicitly."""
    if conn.in_transaction():
        conn.rollback()
    return conn.begin()


def _run(conn: Connection, statements: list[str]) -> None:
    for statement in statements:
        conn.exec_driver_sql(statement)


@pytest.fixture
def migrator(db_cluster: DbCluster, migrated_db: str) -> Iterator[Connection]:
    with connect(db_cluster, "app_migrator", migrated_db) as conn:
        yield conn


def test_rls_and_grants_helpers(
    db_cluster: DbCluster, migrated_db: str, migrator: Connection
) -> None:
    with _begin(migrator):
        migrator.exec_driver_sql("CREATE TABLE public.notes (id uuid PRIMARY KEY, user_id uuid)")
        _run(migrator, helpers.enable_user_rls_sql("notes"))
        _run(migrator, helpers.owner_policy_sql("notes", "purge_owner"))
        _run(migrator, helpers.grant_app_roles_sql("notes", api=["SELECT", "INSERT"]))
        _run(migrator, helpers.block_truncate_sql("notes"))
    assert rls_flags(migrator, "public.notes") == (True, True)
    names = {p.name: p for p in policies(migrator, "public.notes")}
    assert set(names) == {"notes_user_isolation", "notes_purge_owner"}
    assert "current_setting('app.user_id'" in (names["notes_user_isolation"].using or "")
    assert names["notes_purge_owner"].roles == ("purge_owner",)
    assert has_table_privilege(migrator, "app_api", "public.notes", "INSERT")
    assert not has_table_privilege(migrator, "app_api", "public.notes", "DELETE")
    assert not has_table_privilege(migrator, "app_worker", "public.notes", "SELECT")
    assert non_always_triggers(migrator) == []

    alice, bob = uuid.uuid4(), uuid.uuid4()
    with connect(db_cluster, "app_api", migrated_db) as api:
        with api.begin():  # fail closed: no context -> no rows, insert refused
            assert api.exec_driver_sql("SELECT count(*) FROM public.notes").scalar_one() == 0
        with api.begin():
            api.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(alice)})
            api.execute(
                text("INSERT INTO public.notes VALUES (:i, :u)"), {"i": uuid.uuid4(), "u": alice}
            )
        with api.begin():
            api.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(alice)})
            foreign = text("INSERT INTO public.notes VALUES (:i, :u)")
            with pytest.raises(DBAPIError) as exc:
                api.execute(foreign, {"i": uuid.uuid4(), "u": bob})
            api.rollback()
        assert getattr(exc.value.orig, "sqlstate", None) == "42501"  # WITH CHECK
        with api.begin():
            api.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(bob)})
            assert api.exec_driver_sql("SELECT count(*) FROM public.notes").scalar_one() == 0


@pytest.mark.sec("SEC-DB-11")
def test_block_truncate_raises_even_after_a_mistaken_grant(
    db_cluster: DbCluster, migrated_db: str, migrator: Connection
) -> None:
    with _begin(migrator):
        migrator.exec_driver_sql("CREATE TABLE public.guarded (id int)")
        _run(migrator, helpers.block_truncate_sql("guarded"))
        migrator.exec_driver_sql("GRANT TRUNCATE ON public.guarded TO app_api")  # the mistake
    (trigger,) = triggers(migrator, "public.guarded")
    assert (trigger.enabled, trigger.statement_level) == ("A", True)
    with connect(db_cluster, "app_api", migrated_db) as api, pytest.raises(DBAPIError) as exc:
        api.exec_driver_sql("TRUNCATE public.guarded")
    assert getattr(exc.value.orig, "sqlstate", None) == "42501"
    assert "TRUNCATE is not permitted" in str(exc.value.orig)
    with _begin(migrator):
        migrator.exec_driver_sql("TRUNCATE public.guarded")  # app_migrator still may


@pytest.mark.sec("SEC-DB-08")
def test_harden_definer_function_end_to_end(
    db_cluster: DbCluster, migrated_db: str, migrator: Connection
) -> None:
    signature = "public.probe_definer(integer)"
    with _begin(migrator):
        migrator.exec_driver_sql(
            "CREATE FUNCTION public.probe_definer(p integer) RETURNS text "
            "LANGUAGE sql AS $$ SELECT current_user::text $$"
        )
        _run(
            migrator, helpers.harden_definer_function_sql(signature, "identity_owner", ["app_api"])
        )
    info = function_info(migrator, signature)
    assert info.owner == "identity_owner"
    assert info.security_definer
    assert info.config == ("search_path=pg_catalog, pg_temp",)
    assert (signature, "identity_owner", info.config) in definer_functions(migrator)
    assert not public_can_execute(migrator, signature)
    assert has_function_privilege(migrator, "app_api", signature)
    assert not has_function_privilege(migrator, "app_worker", signature)
    # The transient CREATE grant is gone again.
    assert not has_schema_privilege(migrator, "identity_owner", "public", "CREATE")

    with connect(db_cluster, "app_api", migrated_db) as api:
        assert api.exec_driver_sql("SELECT public.probe_definer(1)").scalar_one() == (
            "identity_owner"
        )
    with connect(db_cluster, "app_worker", migrated_db) as worker, pytest.raises(DBAPIError):
        worker.exec_driver_sql("SELECT public.probe_definer(1)")

    # No inherited ownership: app_migrator cannot replace the owner's function directly
    # (it could still DROP it as owner of schema public); replace/drop go through as_owner.
    with pytest.raises(DBAPIError) as exc, _begin(migrator):
        migrator.exec_driver_sql(
            "CREATE OR REPLACE FUNCTION public.probe_definer(p integer) RETURNS text "
            "LANGUAGE sql AS $$ SELECT 'replaced'::text $$"
        )
    assert getattr(exc.value.orig, "sqlstate", None) == "42501"
    with _begin(migrator):
        _run(migrator, helpers.as_owner_sql("identity_owner", [f"DROP FUNCTION {signature}"]))
    assert migrator.exec_driver_sql("SELECT current_user").scalar_one() == "app_migrator"
    assert not has_schema_privilege(migrator, "identity_owner", "public", "CREATE")


def test_view_helper_creates_security_invoker_view(migrator: Connection) -> None:
    with _begin(migrator):
        _run(migrator, helpers.create_view_sql("probe_v", "SELECT 1 AS one"))
    assert views_without_security_invoker(migrator) == []
    with _begin(migrator):
        migrator.exec_driver_sql("CREATE VIEW public.bad_v AS SELECT 1 AS one")
    assert views_without_security_invoker(migrator) == ["bad_v"]  # the check is sensitive


def test_baseline_block_truncate_function_is_hardened(migrator: Connection) -> None:
    info = function_info(migrator, "public.block_truncate()")
    assert info.owner == "app_migrator"
    assert not info.security_definer
    assert info.config == ("search_path=pg_catalog, pg_temp",)
    assert not public_can_execute(migrator, "public.block_truncate()")
    # baseline adds no definer; every definer at head is one the matrix lists (P1-T07 on)
    assert {sig for sig, _, _ in definer_functions(migrator)} == set(EXPECTED_DEFINERS)
