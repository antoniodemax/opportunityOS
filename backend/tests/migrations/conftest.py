"""Shared helpers for the migration/DB suite (fixtures live in tests/conftest.py)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlalchemy import Connection, create_engine, pool

from tests.conftest import DbCluster


@contextmanager
def connect(cluster: DbCluster, role: str, database: str) -> Iterator[Connection]:
    """One non-pooled connection as ``role`` (never the superuser for assertions)."""
    engine = create_engine(cluster.url(role, database), poolclass=pool.NullPool)
    try:
        with engine.connect() as conn:
            yield conn
    finally:
        engine.dispose()


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/migrations" in str(item.fspath):
            item.add_marker(pytest.mark.db)
