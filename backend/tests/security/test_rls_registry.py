"""Tenant table registry (P1-T08 acceptance 1 and 6; DATABASE_SCHEMA 2.2, 2.3; NFR-SEC-2).

The registry (``app.platform.registry.TABLES``) lists every table with its ownership class.
Against the migrated schema this test fails for:
- any table that is not listed (including ``users`` once P1-T09 creates it);
- a listed table that should exist but does not, or a ``planned`` one that now exists;
- any table with a ``user_id`` column that is not class U/C, or whose RLS is not ENABLED and
  FORCED (``audit_principals`` is U-like, 2.2);
- a U/C table without the fail-closed ``app.user_id`` policy on its owner column.
"""

from __future__ import annotations

import pytest
from app.platform.registry import (
    TABLES,
    USER_OWNED,
    Ownership,
    TableEntry,
)
from migrations.helpers import enable_user_rls_sql
from sqlalchemy import Connection, text

from tests.security.registry_check import registry_violations

# --- Static checks ------------------------------------------------------------------------------


def test_users_is_the_class_u_root() -> None:
    entry = TABLES["public.users"]
    assert entry.ownership is Ownership.U
    assert entry.owner_column == "id"
    assert "public.users" in USER_OWNED


def test_audit_principals_is_u_like() -> None:
    entry = TABLES["public.audit_principals"]
    assert entry.ownership is Ownership.U
    assert entry.owner_column == "user_id"


def test_user_owned_is_exactly_the_u_and_c_tables() -> None:
    assert set(USER_OWNED) == {
        name for name, e in TABLES.items() if e.ownership in (Ownership.U, Ownership.C)
    }
    for name, entry in TABLES.items():
        assert entry.name == name
        if entry.ownership in (Ownership.U, Ownership.C):
            assert entry.owner_column, name
        else:
            assert entry.owner_column is None, name
            assert not entry.models, name


# --- Live catalog -------------------------------------------------------------------------------


@pytest.mark.db
def test_registry_matches_the_migrated_schema(migrator: Connection) -> None:
    assert registry_violations(migrator, TABLES) == []


@pytest.mark.db
def test_unlisted_user_table_without_rls_fails(migrator: Connection) -> None:
    with migrator.begin():
        migrator.execute(text("CREATE TABLE public.t08_neg (id uuid PRIMARY KEY, user_id uuid)"))
    problems = registry_violations(migrator, TABLES)
    assert "public.t08_neg: not in the tenant table registry" in problems
    assert "public.t08_neg: has user_id but RLS is not enabled" in problems
    assert "public.t08_neg: has user_id but RLS is not forced" in problems


@pytest.mark.db
def test_enabled_but_not_forced_rls_fails(migrator: Connection) -> None:
    with migrator.begin():
        migrator.execute(text("CREATE TABLE public.t08_neg (id uuid PRIMARY KEY, user_id uuid)"))
        migrator.execute(text("ALTER TABLE public.t08_neg ENABLE ROW LEVEL SECURITY"))
    tables = {**TABLES, "public.t08_neg": TableEntry("public.t08_neg", Ownership.U, "user_id")}
    problems = registry_violations(migrator, tables)
    assert problems == [
        "public.t08_neg: has user_id but RLS is not forced",
        "public.t08_neg: no fail-closed app.user_id policy on user_id",
    ]


@pytest.mark.db
def test_user_id_table_listed_as_global_fails(migrator: Connection) -> None:
    with migrator.begin():
        migrator.execute(text("CREATE TABLE public.t08_neg (id uuid PRIMARY KEY, user_id uuid)"))
        for statement in enable_user_rls_sql("t08_neg"):
            migrator.execute(text(statement))
    tables = {**TABLES, "public.t08_neg": TableEntry("public.t08_neg", Ownership.G)}
    assert registry_violations(migrator, tables) == [
        "public.t08_neg: has user_id but is class G (must be U or C)"
    ]
    tables["public.t08_neg"] = TableEntry("public.t08_neg", Ownership.U, "user_id")
    assert registry_violations(migrator, tables) == []


@pytest.mark.db
def test_listed_table_missing_and_planned_table_present_fail(migrator: Connection) -> None:
    tables = {
        **TABLES,
        "public.t08_ghost": TableEntry("public.t08_ghost", Ownership.S),
        "public.audit_events": TableEntry("public.audit_events", Ownership.S, planned="P9-T99"),
    }
    problems = registry_violations(migrator, tables)
    assert "public.t08_ghost: listed but not in the schema" in problems
    assert "public.audit_events: listed as planned (P9-T99) but exists; update the registry" in (
        problems
    )
