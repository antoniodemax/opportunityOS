"""P1-T28 fixtures: one SCRATCH database per module seeded with 10k SYNTHETIC jobs and 100
synthetic users (tests.integration.perf.seed). Never touches the dev ``opportunity`` database:
the scratch database is created and dropped by the shared harness (tests/conftest.py)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from alembic import command

from tests.conftest import DbCluster, alembic_cfg, create_scratch_database, drop_scratch_database
from tests.integration.conftest import Db
from tests.integration.identity.conftest import ienv
from tests.integration.perf import seed

__all__ = ["SeededDb", "ienv", "seeded"]


@dataclass
class SeededDb:
    db: Db
    users: list[uuid.UUID]


@pytest.fixture(scope="module")
def seeded(db_cluster: DbCluster) -> Iterator[SeededDb]:
    name = create_scratch_database(db_cluster)
    handle = Db(db_cluster, name)
    try:
        command.upgrade(alembic_cfg(db_cluster, name), "head")  # type: ignore[arg-type]
        users = seed.seed_all(handle)
        yield SeededDb(handle, users)
    finally:
        handle.dispose()
        drop_scratch_database(db_cluster, name)
