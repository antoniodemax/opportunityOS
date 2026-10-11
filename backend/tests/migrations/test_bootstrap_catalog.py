"""Role and bootstrap catalog assertions (SEC-DB-08 TEMP part, SEC-DB-10, SEC-DB-11 defaults).

Every assertion connects as a project role (app_api, app_worker or app_migrator), never as the
superuser; the superuser only created the scratch database and applied grants.sql.
"""

from __future__ import annotations

import pytest
from migrations.helpers import grant_app_roles_sql
from sqlalchemy.exc import DBAPIError

from tests.conftest import DbCluster
from tests.migrations.conftest import connect
from tests.migrations.schema_assertions import (
    ALL_PROJECT_ROLES,
    APP_ROLES,
    MIGRATOR,
    OWNER_ROLES,
    has_database_privilege,
    has_schema_privilege,
    has_table_privilege,
    members_of,
    memberships_of,
    parameter_acl_grantees,
    role_attributes,
    role_settings,
)

pytestmark = pytest.mark.sec("SEC-DB-10")

EXPECTED_ROLE_SETTINGS = {
    "app_api": {
        "lock_timeout": "3s",
        "idle_in_transaction_session_timeout": "30s",
        "statement_timeout": "15s",
        "log_parameter_max_length_on_error": "0",
    },
    "app_worker": {
        "lock_timeout": "3s",
        "idle_in_transaction_session_timeout": "60s",
        "statement_timeout": "120s",
        "log_parameter_max_length_on_error": "0",
    },
}


@pytest.mark.parametrize("as_role", APP_ROLES)
@pytest.mark.parametrize("role", ALL_PROJECT_ROLES)
def test_no_project_role_is_privileged(
    db_cluster: DbCluster, migrated_db: str, as_role: str, role: str
) -> None:
    with connect(db_cluster, as_role, migrated_db) as conn:
        attrs = role_attributes(conn, role)
    assert not attrs.superuser
    assert not attrs.bypassrls
    assert not attrs.createrole
    assert not attrs.createdb
    assert not attrs.replication
    assert attrs.canlogin == (role in (MIGRATOR, *APP_ROLES))


@pytest.mark.parametrize("role", APP_ROLES)
def test_app_roles_are_members_of_no_role(
    db_cluster: DbCluster, migrated_db: str, role: str
) -> None:
    with connect(db_cluster, role, migrated_db) as conn:
        assert memberships_of(conn, role) == []


@pytest.mark.parametrize("role", OWNER_ROLES)
def test_owner_roles_member_of_nothing_and_only_migrator_holds_set(
    db_cluster: DbCluster, migrated_db: str, role: str
) -> None:
    with connect(db_cluster, "app_api", migrated_db) as conn:
        assert memberships_of(conn, role) == []
        assert members_of(conn, role) == [MIGRATOR]


def test_migrator_membership_is_set_only(db_cluster: DbCluster, migrated_db: str) -> None:
    """P1-T03 decision: SET TRUE (ALTER ... OWNER / SET ROLE), INHERIT FALSE, ADMIN FALSE."""
    with connect(db_cluster, "app_api", migrated_db) as conn:
        rows = memberships_of(conn, MIGRATOR)
    assert sorted(m.role for m in rows) == sorted(OWNER_ROLES)
    for membership in rows:
        assert membership.set is True
        assert membership.inherit is False
        assert membership.admin is False


def test_no_project_role_in_predefined_roles_or_parameter_acl(
    db_cluster: DbCluster, migrated_db: str
) -> None:
    with connect(db_cluster, "app_worker", migrated_db) as conn:
        for role in ALL_PROJECT_ROLES:
            assert not [m for m in memberships_of(conn, role) if m.role.startswith("pg_")]
        acl = parameter_acl_grantees(conn)
    assert not [row for row in acl if any(role + "=" in row[1] for role in ALL_PROJECT_ROLES)]


@pytest.mark.parametrize("role", APP_ROLES)
def test_role_settings_pinned(db_cluster: DbCluster, migrated_db: str, role: str) -> None:
    with connect(db_cluster, role, migrated_db) as conn:
        assert role_settings(conn, role) == EXPECTED_ROLE_SETTINGS[role]


@pytest.mark.sec("SEC-DB-08")
@pytest.mark.parametrize("role", ALL_PROJECT_ROLES)
def test_temp_revoked_for_every_project_role(
    db_cluster: DbCluster, migrated_db: str, role: str
) -> None:
    with connect(db_cluster, "app_api", migrated_db) as conn:
        assert not has_database_privilege(conn, role, "TEMPORARY")


@pytest.mark.sec("SEC-DB-08")
@pytest.mark.parametrize("role", APP_ROLES)
def test_app_role_cannot_create_temp_table(
    db_cluster: DbCluster, migrated_db: str, role: str
) -> None:
    with connect(db_cluster, role, migrated_db) as conn, pytest.raises(DBAPIError) as exc:
        conn.exec_driver_sql("CREATE TEMP TABLE shadow (x int)")
    assert getattr(exc.value.orig, "sqlstate", None) == "42501"  # insufficient_privilege


@pytest.mark.parametrize("role", [*APP_ROLES, *OWNER_ROLES])
def test_no_create_on_public_or_ext_and_no_ext_usage_for_app_roles(
    db_cluster: DbCluster, migrated_db: str, role: str
) -> None:
    with connect(db_cluster, "app_api", migrated_db) as conn:
        assert not has_schema_privilege(conn, role, "public", "CREATE")
        assert not has_schema_privilege(conn, role, "ext", "CREATE")
        assert has_schema_privilege(conn, role, "ext", "USAGE") == (role in OWNER_ROLES)


@pytest.mark.parametrize("role", APP_ROLES)
def test_app_roles_cannot_call_pgcrypto(db_cluster: DbCluster, migrated_db: str, role: str) -> None:
    with connect(db_cluster, role, migrated_db) as conn, pytest.raises(DBAPIError) as exc:
        conn.exec_driver_sql("SELECT ext.digest('x', 'sha256')")
    assert getattr(exc.value.orig, "sqlstate", None) == "42501"


@pytest.mark.sec("SEC-DB-11")
def test_grant_app_roles_removes_a_mistaken_grant_all(
    db_cluster: DbCluster, migrated_db: str
) -> None:
    """The default-privileges REVOKE in grants.sql is a documented no-op; the control that
    matters is grant_app_roles, which re-asserts exact grants after any mistake (RG1 L2)."""
    with connect(db_cluster, MIGRATOR, migrated_db) as conn, conn.begin():
        conn.exec_driver_sql("CREATE TABLE public.defaults_probe (id int)")
        for role in APP_ROLES:  # PostgreSQL's built-in defaults grant nothing
            assert not has_table_privilege(conn, role, "public.defaults_probe", "TRUNCATE")
        conn.exec_driver_sql("GRANT ALL ON public.defaults_probe TO app_api")  # the mistake
        assert has_table_privilege(conn, "app_api", "public.defaults_probe", "TRUNCATE")
        for statement in grant_app_roles_sql("defaults_probe", api=["SELECT"]):
            conn.exec_driver_sql(statement)
        assert not has_table_privilege(conn, "app_api", "public.defaults_probe", "TRUNCATE")
        for privilege in ("INSERT", "UPDATE", "DELETE", "REFERENCES", "TRIGGER"):
            assert not has_table_privilege(conn, "app_api", "public.defaults_probe", privilege)
        assert has_table_privilege(conn, "app_api", "public.defaults_probe", "SELECT")
        conn.exec_driver_sql("DROP TABLE public.defaults_probe")


def test_app_roles_can_read_alembic_version_only(db_cluster: DbCluster, migrated_db: str) -> None:
    with connect(db_cluster, "app_api", migrated_db) as conn:
        for role in APP_ROLES:
            assert has_table_privilege(conn, role, "public.alembic_version", "SELECT")
            for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                assert not has_table_privilege(conn, role, "public.alembic_version", privilege)


def test_database_owned_by_migrator(db_cluster: DbCluster, migrated_db: str) -> None:
    with connect(db_cluster, "app_api", migrated_db) as conn:
        owner = conn.exec_driver_sql(
            "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = current_database()"
        ).scalar_one()
    assert owner == MIGRATOR


def test_grants_sql_is_idempotent(db_cluster: DbCluster, migrated_db: str) -> None:
    from tests.conftest import GRANTS_SQL

    db_cluster.admin_exec(GRANTS_SQL.read_text(encoding="utf-8"), database=migrated_db)
    with connect(db_cluster, "app_api", migrated_db) as conn:
        assert role_settings(conn, "app_api") == EXPECTED_ROLE_SETTINGS["app_api"]
        assert sorted(m.role for m in memberships_of(conn, MIGRATOR)) == sorted(OWNER_ROLES)
