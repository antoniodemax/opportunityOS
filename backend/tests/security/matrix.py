"""Cross-user matrix generator (P1-T08 acceptance 5; ADR 0004 item 3, NFR-SEC-2.2).

Each later task that adds a class U/C table registers a ``MatrixResource`` in ``RESOURCES``
(key = schema-qualified table name, as in ``app.platform.registry.USER_OWNED``):
- ``create(db, owner)`` writes one row owned by ``owner`` through the application layer and
  returns its id;
- ``snapshot(db, row_id)`` returns the stored row (read as the superuser), None when gone;
- ``read``/``update``/``delete(session, scope, row_id)`` call the real repository/service and
  must raise ``NotFound`` (404) when the row is not the scope's.

``matrix_failures`` runs read, update and delete as user B against user A's row and reports
anything other than ``NotFound`` plus any change to A's row. ``matrix_factory`` yields the
session factory for a mode: ``app_api`` (RLS on) or a test-only BYPASSRLS member of ``app_api``
(RLS off, proving the application filter alone holds).
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum

from app.platform.db import create_db_engine, session_factory
from app.platform.errors import NotFound
from app.platform.tenancy import RequestContext, TenantScope, scoped_transaction
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from tests.integration.conftest import Db

Operation = Callable[[Session, TenantScope, uuid.UUID], object]


@dataclass(frozen=True)
class MatrixResource:
    table: str
    create: Callable[[Db, uuid.UUID], uuid.UUID]
    snapshot: Callable[[Db, uuid.UUID], object]
    read: Operation
    update: Operation
    delete: Operation


# Registered resources (none yet; P1-T09 onward add theirs).
RESOURCES: dict[str, MatrixResource] = {}


class Mode(StrEnum):
    RLS_ENABLED = "rls_enabled"
    RLS_DISABLED = "rls_disabled"


def scope_for(user_id: uuid.UUID) -> TenantScope:
    """A scope as the request path builds it (verified session principal)."""
    return TenantScope.of(
        RequestContext(
            user_id=user_id,
            role="user",
            session_id=uuid.uuid4(),
            email_verified=True,
            reauth_at=None,
        )
    )


@contextmanager
def matrix_factory(db: Db, mode: Mode) -> Iterator[sessionmaker[Session]]:
    if mode is Mode.RLS_ENABLED:
        yield db.factory("app_api")
        return
    role = f"oos_t_bypass_{secrets.token_hex(6)}"
    password = secrets.token_urlsafe(24)
    db.cluster.admin_exec(
        f"CREATE ROLE {role} LOGIN BYPASSRLS PASSWORD '{password}' IN ROLE app_api"
    )
    url = make_url(db.url("app_api")).set(username=role, password=password)
    engine = create_db_engine(url.render_as_string(False), pool_size=2, max_overflow=0)
    try:
        yield session_factory(engine)
    finally:
        engine.dispose()
        db.cluster.admin_exec(f"DROP ROLE {role}")


def matrix_failures(db: Db, factory: sessionmaker[Session], resource: MatrixResource) -> list[str]:
    user_a, user_b = uuid.uuid4(), uuid.uuid4()
    row_id = resource.create(db, user_a)
    before = resource.snapshot(db, row_id)
    failures: list[str] = []
    if before is None:
        return ["create: user A's row was not stored"]
    for name, op in (
        ("read", resource.read),
        ("update", resource.update),
        ("delete", resource.delete),
    ):
        try:
            scope_b = scope_for(user_b)
            with scoped_transaction(factory, scope_b) as session:
                op(session, scope_b, row_id)
        except NotFound:
            continue
        except Exception as exc:  # any other outcome is a matrix failure, reported by class
            failures.append(f"{name}: raised {type(exc).__name__} (expected NotFound)")
            continue
        failures.append(f"{name}: user B got user A's row (expected NotFound)")
    if resource.snapshot(db, row_id) != before:
        failures.append("user A's row changed or vanished")
    return failures
