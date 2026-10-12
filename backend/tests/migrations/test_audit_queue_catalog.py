"""Catalog assertions for revision 0002_audit_queue (TEST_STRATEGY 5 M-catalog; SEC-DB-08/10/11).

Hand-written objects (triggers, RLS, definers) are invisible to ``alembic check``; this file
asserts them from ``pg_catalog``. The privilege matrix itself is SEC-DB-09
(``privilege_matrix.py``).
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError

from tests.conftest import DbCluster
from tests.migrations import definer_lint
from tests.migrations.conftest import connect
from tests.migrations.privilege_matrix import EXPECTED_DEFINERS
from tests.migrations.schema_assertions import (
    definer_functions,
    non_always_triggers,
    policies,
    public_can_execute,
    rls_flags,
    triggers,
)

NEW_TABLES = (
    "public.background_jobs",
    "public.audit_events",
    "public.audit_chain_heads",
    "public.audit_principals",
    "public.auth_failure_events",
)
EXPECTED_TRIGGERS = {
    "public.background_jobs": {
        ("background_jobs_defaults", "background_jobs_defaults", False),
        ("background_jobs_worker_guard", "background_jobs_worker_guard", False),
        ("background_jobs_block_truncate", "block_truncate", True),
    },
    "public.audit_events": {
        ("audit_events_immutable", "audit_events_immutable", False),
        ("audit_events_block_truncate", "block_truncate", True),
    },
    "public.audit_chain_heads": {
        ("audit_chain_heads_guard", "audit_chain_heads_guard", False),
        ("audit_chain_heads_block_truncate", "block_truncate", True),
    },
    "public.audit_principals": {("audit_principals_block_truncate", "block_truncate", True)},
    "public.auth_failure_events": {("auth_failure_events_block_truncate", "block_truncate", True)},
}


@pytest.fixture
def migrator(db_cluster: DbCluster, migrated_db: str) -> Iterator[Connection]:
    with connect(db_cluster, "app_migrator", migrated_db) as conn:
        yield conn


def test_triggers_exist_and_are_enable_always(migrator: Connection) -> None:
    for table, expected in EXPECTED_TRIGGERS.items():
        got = {(t.name, t.function, t.statement_level) for t in triggers(migrator, table)}
        assert got == expected, table
        assert all(t.enabled == "A" for t in triggers(migrator, table)), table
    assert non_always_triggers(migrator) == []


def test_audit_principals_rls_forced_with_owner_policies(migrator: Connection) -> None:
    assert rls_flags(migrator, "public.audit_principals") == (True, True)
    names = {(p.name, p.roles) for p in policies(migrator, "public.audit_principals")}
    assert names == {
        ("audit_principals_user_isolation", ("public",)),
        ("audit_principals_audit_owner", ("audit_owner",)),
        ("audit_principals_purge_owner", ("purge_owner",)),
    }


@pytest.mark.sec("SEC-DB-08")
def test_every_definer_follows_the_template(migrator: Connection) -> None:
    definers = definer_functions(migrator)
    # every definer at head is listed in the privilege matrix with its owner (0002 + 0003)
    assert len(definers) == len(EXPECTED_DEFINERS)
    for signature, owner, config in definers:
        assert config == ("search_path=pg_catalog, pg_temp",), signature
        assert owner == EXPECTED_DEFINERS[signature][0], signature
        assert not public_can_execute(migrator, signature), signature


@pytest.mark.sec("SEC-DB-08")
def test_prosrc_lint_is_clean_for_every_function(migrator: Connection) -> None:
    assert definer_lint.lint_database(migrator) == []
    # block_truncate + 3 trigger guards + defaults + retention_purge + audit core/7 entry points
    assert definer_lint.linted_count(migrator) >= 13


@pytest.mark.sec("SEC-DB-08")
@pytest.mark.parametrize(
    ("source", "tokens"),
    [
        ("BEGIN DELETE FROM background_jobs; END", ["background_jobs"]),
        ("BEGIN v := clock_timestamp(); END", ["clock_timestamp"]),
        ("BEGIN IF NEW.a IS DISTINCT FROM OLD.a THEN NULL; END IF; END", []),
        ("BEGIN PERFORM public.f(pg_catalog.now()); END", []),
    ],
)
def test_lint_unit(source: str, tokens: list[str]) -> None:
    assert [f.token for f in definer_lint.lint_source("f", source)] == tokens


@pytest.mark.sec("SEC-DB-11")
@pytest.mark.parametrize("table", NEW_TABLES)
def test_truncate_trigger_raises_after_a_mistaken_grant(
    db_cluster: DbCluster, migrated_db: str, migrator: Connection, table: str
) -> None:
    with migrator.begin():
        migrator.exec_driver_sql(f"GRANT TRUNCATE ON {table} TO app_worker")
    with (
        connect(db_cluster, "app_worker", migrated_db) as conn,
        pytest.raises(DBAPIError) as info,
        conn.begin(),
    ):
        conn.exec_driver_sql(f"TRUNCATE {table}")
    assert getattr(info.value.orig, "sqlstate", None) == "42501"
    assert "TRUNCATE is not permitted" in str(info.value.orig)


def test_named_partial_unique_indexes(migrator: Connection) -> None:
    rows = migrator.exec_driver_sql(
        "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' "
        "AND indexname IN ('uq_jobs_dedupe', 'ix_bg_jobs_due', "
        "'uq_audit_one_consumed_per_approval') ORDER BY 1"
    ).all()
    defs = {r[0]: r[1] for r in rows}
    assert "UNIQUE" in defs["uq_jobs_dedupe"]
    assert "WHERE (status = ANY" in defs["uq_jobs_dedupe"]
    assert (
        "WHERE (action = 'approval.consumed'::text)" in defs["uq_audit_one_consumed_per_approval"]
    )
    assert "ix_bg_jobs_due" in defs
