"""Spike fixtures. Reuses the DB harness of tests/conftest.py (scratch DBs, grants.sql bootstrap).

The superuser URL is used only to create/drop scratch databases and apply grants.sql (harness);
the spike schema is applied and seeded as ``app_migrator``; every assertion connects as
``app_api``, ``app_worker`` or (for catalog/owner-role checks) ``app_migrator``.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field

import pytest
from sqlalchemy import text
from tests.conftest import (  # noqa: F401  (fixtures re-exported for this directory)
    DbCluster,
    _clean_env,
    alembic_cfg,
    create_scratch_database,
    db_cluster,
    drop_scratch_database,
)
from tests.migrations.conftest import connect

from spikes.rls_pooling import schema

N_USERS = 12


@dataclass(frozen=True)
class SeedUser:
    id: uuid.UUID
    email_normalized: str
    password_hash: str
    session_id: uuid.UUID
    session_token_hash: bytes
    verify_token_hash: bytes
    n_notes: int
    role: str


@dataclass
class SpikeDb:
    name: str
    users: list[SeedUser]
    keys: dict[int, bytes] = field(default_factory=dict)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "spikes/rls_pooling" in str(item.fspath):
            item.add_marker(pytest.mark.db)


def _seed_users() -> list[SeedUser]:
    users = []
    for i in range(N_USERS):
        users.append(
            SeedUser(
                id=uuid.uuid4(),
                email_normalized=f"user{i}@example.test",
                password_hash=f"$argon2id$spike-not-a-real-hash-{i}",
                session_id=uuid.uuid4(),
                session_token_hash=hashlib.sha256(secrets.token_bytes(32)).digest(),
                verify_token_hash=hashlib.sha256(secrets.token_bytes(32)).digest(),
                n_notes=i + 1,  # distinct counts: any leak changes a count
                role="admin" if i == 0 else "user",
            )
        )
    return users


def build_spike_db(cluster: DbCluster) -> SpikeDb:
    from alembic import command

    name = create_scratch_database(cluster)
    try:
        # Pinned to the baseline since P1-T07: head now has the real audit tables, which the
        # spike's stand-in schema would collide with (the spike is deleted in P1-T09/T10).
        command.upgrade(alembic_cfg(cluster, name), "0001_baseline")  # type: ignore[arg-type]
        spike = SpikeDb(name=name, users=_seed_users(), keys={1: secrets.token_bytes(32)})
        with connect(cluster, "app_migrator", name) as conn, conn.begin():
            raw = conn.connection.driver_connection
            assert raw is not None
            for statement in schema.statements():
                raw.execute(statement)
            # Seeding as the table owner: FORCE RLS applies to app_migrator too, so each
            # user's rows are written under that user's transaction-local context.
            for user in spike.users:
                conn.execute(
                    text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user.id)}
                )
                conn.execute(
                    text(
                        "INSERT INTO public.users (id, email, email_normalized, password_hash, "
                        "role) VALUES (:id, :e, :e, :ph, :role)"
                    ),
                    {
                        "id": user.id,
                        "e": user.email_normalized,
                        "ph": user.password_hash,
                        "role": user.role,
                    },
                )
                conn.execute(
                    text(
                        "INSERT INTO public.sessions (id, user_id, token_hash, idle_expires_at, "
                        "absolute_expires_at, reauth_at) VALUES (:id, :u, :th, "
                        "now() + interval '30 minutes', now() + interval '8 hours', "
                        "now() - interval '1 minute')"
                    ),
                    {"id": user.session_id, "u": user.id, "th": user.session_token_hash},
                )
                conn.execute(
                    text(
                        "INSERT INTO public.one_time_tokens (id, user_id, purpose, token_hash, "
                        "expires_at) VALUES (:id, :u, 'verify_email', :th, "
                        "now() + interval '1 hour')"
                    ),
                    {"id": uuid.uuid4(), "u": user.id, "th": user.verify_token_hash},
                )
                for n in range(user.n_notes):
                    conn.execute(
                        text("INSERT INTO public.notes (id, user_id, body) VALUES (:i, :u, :b)"),
                        {"i": uuid.uuid4(), "u": user.id, "b": f"note {n} of {user.id}"},
                    )
            for key_id, key in spike.keys.items():
                conn.execute(
                    text("INSERT INTO public.gate_keys (key_id, key) VALUES (:k, :v)"),
                    {"k": key_id, "v": key},
                )
    except BaseException:
        drop_scratch_database(cluster, name)
        raise
    return spike


@pytest.fixture(scope="session")
def spike_db(db_cluster: DbCluster) -> Iterator[SpikeDb]:  # noqa: F811
    """Shared, read-mostly spike database (tests must not leave changes behind)."""
    spike = build_spike_db(db_cluster)
    try:
        yield spike
    finally:
        drop_scratch_database(db_cluster, spike.name)


@pytest.fixture
def fresh_spike_db(db_cluster: DbCluster) -> Iterator[SpikeDb]:  # noqa: F811
    """Private spike database for tests that make deliberate mistakes (grants, TEMP)."""
    spike = build_spike_db(db_cluster)
    try:
        yield spike
    finally:
        drop_scratch_database(db_cluster, spike.name)
