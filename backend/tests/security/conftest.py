"""Security-suite fixtures: a migrated scratch database and role connections (P1-T08).

Reuses the integration ``Db`` handle. Tests that need Postgres carry ``@pytest.mark.db`` and
are BLOCKED-skipped without TEST_ADMIN_URL (FAIL with REQUIRE_DB_TESTS=1).
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import Connection

from tests.conftest import DbCluster
from tests.integration.conftest import Db


@pytest.fixture
def db(db_cluster: DbCluster, migrated_db: str) -> Iterator[Db]:
    handle = Db(db_cluster, migrated_db)
    try:
        yield handle
    finally:
        handle.dispose()


@pytest.fixture
def migrator(db: Db) -> Iterator[Connection]:
    """``app_migrator`` connection (owner of the schema; caller manages transactions)."""
    with db.conn("app_migrator") as conn:
        yield conn
