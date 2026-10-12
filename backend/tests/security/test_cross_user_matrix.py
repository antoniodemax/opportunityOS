"""Generated cross-user matrix (P1-T08 acceptance 5; ADR 0004 item 3, NFR-SEC-2.2).

For every registered resource, user B reads, updates and deletes user A's row through the
application layer and must get ``NotFound`` (404) each time, with A's row unchanged. Each
resource runs twice: as ``app_api`` (RLS on) and as a test-only BYPASSRLS member of
``app_api`` (RLS off), which proves the application filter alone holds.

Zero resources exist today; each later task registers its own in ``tests/security/matrix.py``.
The completeness test fails when a class U/C table in the registry has none.
"""

from __future__ import annotations

import uuid

import pytest
from app.platform.errors import NotFound
from app.platform.registry import USER_OWNED
from app.platform.tenancy import TenantScope, owned_by, scoped_transaction
from migrations.helpers import enable_user_rls_sql
from sqlalchemy import Column, MetaData, Table, Text, Uuid, delete, insert, select, update
from sqlalchemy.orm import Session

from tests.integration.conftest import Db
from tests.security.matrix import (
    RESOURCES,
    MatrixResource,
    Mode,
    matrix_factory,
    matrix_failures,
    scope_for,
)

# --- Completeness (no DB) -----------------------------------------------------------------------


def test_every_user_owned_table_has_a_matrix_resource_or_a_recorded_exemption() -> None:
    missing = [
        name
        for name, entry in USER_OWNED.items()
        if entry.planned is None and entry.matrix_exempt is None and name not in RESOURCES
    ]
    assert missing == []


def test_every_matrix_resource_is_a_registered_user_owned_table() -> None:
    assert set(RESOURCES) <= set(USER_OWNED)
    for name, resource in RESOURCES.items():
        assert resource.table == name


# --- Registered resources (both modes) ----------------------------------------------------------


@pytest.mark.db
@pytest.mark.parametrize("mode", list(Mode))
def test_registered_resources_hide_user_a_rows_from_user_b(db: Db, mode: Mode) -> None:
    with matrix_factory(db, mode) as factory:
        failures = {
            name: matrix_failures(db, factory, resource) for name, resource in RESOURCES.items()
        }
    assert {k: v for k, v in failures.items() if v} == {}


# --- Self-test: the generator catches a leaky repository ----------------------------------------

_FAKE = Table(
    "t08_matrix_fake",
    MetaData(),
    Column("id", Uuid, primary_key=True),
    Column("user_id", Uuid, nullable=False),
    Column("note", Text, nullable=False),
    schema="public",
)


@pytest.fixture
def fake_table(db: Db) -> None:
    statements = [
        "CREATE TABLE public.t08_matrix_fake ("
        "id uuid PRIMARY KEY, user_id uuid NOT NULL, note text NOT NULL)",
        *enable_user_rls_sql("t08_matrix_fake"),
        "GRANT SELECT, INSERT, UPDATE, DELETE ON public.t08_matrix_fake TO app_api",
    ]
    with db.conn("app_migrator") as conn, conn.begin():
        for statement in statements:
            conn.exec_driver_sql(statement)


def _create(db: Db, owner: uuid.UUID) -> uuid.UUID:
    row_id = uuid.uuid4()
    with scoped_transaction(db.factory("app_api"), scope_for(owner)) as s:
        s.execute(insert(_FAKE).values(id=row_id, user_id=owner, note="original"))
    return row_id


def _superuser_row(db: Db, row_id: uuid.UUID) -> object:
    """The row as stored (the superuser bypasses RLS); None when it is gone."""
    with db.conn("postgres") as conn:
        return conn.execute(select(_FAKE).where(_FAKE.c.id == row_id)).one_or_none()


def _scoped_read(s: Session, scope: TenantScope, row_id: uuid.UUID) -> None:
    stmt = select(_FAKE).where(_FAKE.c.id == row_id, owned_by(_FAKE.c.user_id, scope))
    if s.execute(stmt).first() is None:
        raise NotFound()


def _scoped_update(s: Session, scope: TenantScope, row_id: uuid.UUID) -> None:
    stmt = (
        update(_FAKE)
        .where(_FAKE.c.id == row_id, owned_by(_FAKE.c.user_id, scope))
        .values(note="changed")
    )
    if s.execute(stmt).rowcount == 0:  # type: ignore[attr-defined]
        raise NotFound()


def _scoped_delete(s: Session, scope: TenantScope, row_id: uuid.UUID) -> None:
    stmt = delete(_FAKE).where(_FAKE.c.id == row_id, owned_by(_FAKE.c.user_id, scope))
    if s.execute(stmt).rowcount == 0:  # type: ignore[attr-defined]
        raise NotFound()


def _leaky_read(s: Session, scope: TenantScope, row_id: uuid.UUID) -> None:
    del scope  # BUG on purpose: no owner filter
    if s.execute(select(_FAKE).where(_FAKE.c.id == row_id)).first() is None:
        raise NotFound()


def _leaky_update(s: Session, scope: TenantScope, row_id: uuid.UUID) -> None:
    del scope
    if s.execute(update(_FAKE).where(_FAKE.c.id == row_id).values(note="changed")).rowcount == 0:  # type: ignore[attr-defined]
        raise NotFound()


def _leaky_delete(s: Session, scope: TenantScope, row_id: uuid.UUID) -> None:
    del scope
    if s.execute(delete(_FAKE).where(_FAKE.c.id == row_id)).rowcount == 0:  # type: ignore[attr-defined]
        raise NotFound()


SCOPED = MatrixResource(
    "public.t08_matrix_fake", _create, _superuser_row, _scoped_read, _scoped_update, _scoped_delete
)
LEAKY = MatrixResource(
    "public.t08_matrix_fake", _create, _superuser_row, _leaky_read, _leaky_update, _leaky_delete
)


@pytest.mark.db
@pytest.mark.parametrize("mode", list(Mode))
def test_scoped_repository_passes_in_both_modes(db: Db, fake_table: None, mode: Mode) -> None:
    with matrix_factory(db, mode) as factory:
        assert matrix_failures(db, factory, SCOPED) == []


@pytest.mark.db
def test_rls_alone_hides_rows_from_a_leaky_repository(db: Db, fake_table: None) -> None:
    with matrix_factory(db, Mode.RLS_ENABLED) as factory:
        assert matrix_failures(db, factory, LEAKY) == []


@pytest.mark.db
def test_matrix_catches_a_leaky_repository_with_rls_disabled(db: Db, fake_table: None) -> None:
    with matrix_factory(db, Mode.RLS_DISABLED) as factory:
        failures = matrix_failures(db, factory, LEAKY)
    assert failures == [
        "read: user B got user A's row (expected NotFound)",
        "update: user B got user A's row (expected NotFound)",
        "delete: user B got user A's row (expected NotFound)",
        "user A's row changed or vanished",
    ]
