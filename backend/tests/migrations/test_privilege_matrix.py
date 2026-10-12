"""SEC-DB-09 privilege-matrix skeleton (P1-T06 acceptance 9). Grows with every table task:
see tests/migrations/privilege_matrix.py for the data and the rule."""

from __future__ import annotations

import pytest

from tests.conftest import DbCluster
from tests.migrations.conftest import connect
from tests.migrations.privilege_matrix import (
    EXPECTED_COLUMNS,
    EXPECTED_DEFINERS,
    EXPECTED_TABLES,
    matrix_diff,
)

pytestmark = pytest.mark.sec("SEC-DB-09")


def test_privilege_matrix_matches_the_catalog_exactly(
    db_cluster: DbCluster, migrated_db: str
) -> None:
    with connect(db_cluster, "app_api", migrated_db) as conn:
        assert matrix_diff(conn) == []


def test_matrix_flags_unlisted_objects_and_extra_grants(
    db_cluster: DbCluster, migrated_db: str
) -> None:
    """Negative control: the skeleton really fails for each kind of drift."""
    with connect(db_cluster, "app_migrator", migrated_db) as mig, mig.begin():
        mig.exec_driver_sql("CREATE TABLE public.matrix_probe (id int, secret text)")
        mig.exec_driver_sql("GRANT SELECT (id) ON public.matrix_probe TO app_worker")
        mig.exec_driver_sql("GRANT INSERT ON public.alembic_version TO app_api")
        mig.exec_driver_sql(
            "CREATE FUNCTION public.matrix_probe_fn() RETURNS int LANGUAGE sql "
            "SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS 'SELECT 1'"
        )
        problems = matrix_diff(mig)
        listed = matrix_diff(
            mig,
            expected_tables={
                **EXPECTED_TABLES,
                "public.alembic_version": {
                    "app_api": frozenset({"SELECT", "INSERT"}),
                    "app_worker": frozenset({"SELECT"}),
                },
                "public.matrix_probe": {},
            },
            expected_columns={
                **EXPECTED_COLUMNS,
                "public.matrix_probe": {"app_worker": frozenset({("SELECT", "id")})},
            },
            # Even when "expected", PUBLIC EXECUTE on a definer is always a problem.
            expected_definers={
                **EXPECTED_DEFINERS,
                "public.matrix_probe_fn()": ("app_migrator", frozenset({"PUBLIC"})),
            },
        )
        mig.rollback()
    joined = "\n".join(problems)
    assert "unlisted relation public.matrix_probe" in joined
    assert "public.alembic_version: table privileges" in joined
    assert "unlisted definer public.matrix_probe_fn()" in joined
    assert "definer public.matrix_probe_fn() is executable by PUBLIC" in joined
    assert listed == ["definer public.matrix_probe_fn() is executable by PUBLIC"]
