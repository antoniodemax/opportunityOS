"""Integration fixtures (P1-T07): a migrated scratch database per test, role connections.

Assertions about privileges always run as ``app_api``, ``app_worker`` or ``app_migrator``; the
superuser is used only to create/drop scratch databases and roles and to simulate tampering
(TEST_STRATEGY 4.2, "a superuser edit" for the audit chain).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import pytest
from app.platform.db import create_db_engine, session_factory
from sqlalchemy import Connection, Engine, create_engine, pool, text
from sqlalchemy.orm import Session, sessionmaker

from tests.conftest import DbCluster


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/integration" in str(item.fspath):
            item.add_marker(pytest.mark.db)


@dataclass
class Db:
    cluster: DbCluster
    name: str
    _engines: list[Engine] = field(default_factory=list)

    def url(self, role: str) -> str:
        return self.cluster.url(role, self.name)

    @contextmanager
    def conn(self, role: str) -> Iterator[Connection]:
        """One non-pooled connection (caller manages transactions)."""
        engine = create_engine(self.url(role), poolclass=pool.NullPool)
        try:
            with engine.connect() as conn:
                yield conn
        finally:
            engine.dispose()

    def factory(self, role: str, *, pool_size: int = 2) -> sessionmaker[Session]:
        """The runtime engine (pool reset hook included), as the API/worker build it."""
        engine = create_db_engine(self.url(role), pool_size=pool_size, max_overflow=0)
        self._engines.append(engine)
        return session_factory(engine)

    def run(self, role: str, sql: str, **params: Any) -> list[tuple[Any, ...]]:
        """Execute one statement in its own committed transaction; returns rows if any."""
        with self.conn(role) as conn, conn.begin():
            result = conn.execute(text(sql), params)
            return [tuple(r) for r in result] if result.returns_rows else []

    def admin(self, *statements: str) -> None:
        self.cluster.admin_exec(*statements, database=self.name)

    def dispose(self) -> None:
        for engine in self._engines:
            engine.dispose()


@pytest.fixture
def db(db_cluster: DbCluster, migrated_db: str) -> Iterator[Db]:
    handle = Db(db_cluster, migrated_db)
    try:
        yield handle
    finally:
        handle.dispose()


def add_user(
    db: Db,
    user_id: uuid.UUID | None = None,
    *,
    email: str | None = None,
    password_hash: str = "$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHQ$aGFzaGhhc2hoYXNoaGFzaA",  # noqa: S107
    verified: bool = False,
    status: str = "active",
) -> tuple[uuid.UUID, uuid.UUID]:
    """Insert a ``users`` row as the owner CLI would (app_migrator): (user_id, principal_id).

    FORCE RLS binds app_migrator too (P1-T06 F2), so the row is written under that user's
    transaction-local context; the AFTER INSERT trigger creates the audit principal (P1-T09).
    """
    uid = user_id or uuid.uuid4()
    principal = uuid.uuid4()
    with db.conn("app_migrator") as conn, conn.begin():
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(uid)})
        conn.execute(
            text(
                "INSERT INTO public.users (id, email, email_normalized, password_hash, "
                "audit_principal_id, email_verified_at, status) VALUES (:u, :e, :e, :pw, :p, "
                "CASE WHEN :v THEN now() END, :s)"
            ),
            {
                "u": uid,
                "e": email or f"{uid.hex[:12]}@example.test",
                "pw": password_hash,
                "p": principal,
                "v": verified,
                "s": status,
            },
        )
    return uid, principal


def add_principal(db: Db, user_id: uuid.UUID | None = None) -> tuple[uuid.UUID, uuid.UUID]:
    """(user_id, principal_id) of a fresh user (the P1-T09 trigger creates the principal)."""
    return add_user(db, user_id)
