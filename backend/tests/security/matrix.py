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

from app.identity import repo as identity_repo
from app.platform.db import create_db_engine, session_factory
from app.platform.errors import NotFound
from app.platform.tenancy import RequestContext, TenantScope, scoped_transaction
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from tests.integration.conftest import Db, add_user

Operation = Callable[[Session, TenantScope, uuid.UUID], object]


@dataclass(frozen=True)
class MatrixResource:
    table: str
    create: Callable[[Db, uuid.UUID], uuid.UUID]
    snapshot: Callable[[Db, uuid.UUID], object]
    read: Operation
    update: Operation
    delete: Operation


# --- P1-T09/T10 identity resources -------------------------------------------------------------
# app_api has no UPDATE/DELETE on sessions, tokens or acceptances and UPDATE only on
# users.profile_revision (privilege matrix, SEC-DB-09). Where no write path exists, the
# "update"/"delete" operations exercise the only application path (the scoped lookup that
# precedes any write) and must still be NotFound for another user's row.


def _admin_rows(db: Db, sql: str) -> list[tuple[object, ...]]:
    from sqlalchemy import create_engine, pool

    engine = create_engine(db.url("postgres"), poolclass=pool.NullPool)
    try:
        with engine.connect() as conn:
            return [tuple(r) for r in conn.execute(text(sql))]
    finally:
        engine.dispose()


def _create_user(db: Db, owner: uuid.UUID) -> uuid.UUID:
    add_user(db, owner)
    return owner


def _create_session(db: Db, owner: uuid.UUID) -> uuid.UUID:
    add_user(db, owner)
    sid = uuid.uuid4()
    with db.conn("app_migrator") as conn, conn.begin():
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(owner)})
        conn.execute(
            text(
                "INSERT INTO public.sessions (id, user_id, token_hash, idle_expires_at, "
                "absolute_expires_at) VALUES (:id, :u, :h, now() + interval '30 minutes', "
                "now() + interval '8 hours')"
            ),
            {"id": sid, "u": owner, "h": secrets.token_bytes(32)},
        )
    return sid


def _create_token(db: Db, owner: uuid.UUID) -> uuid.UUID:
    add_user(db, owner)
    tid = uuid.uuid4()
    with db.conn("app_migrator") as conn, conn.begin():
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(owner)})
        conn.execute(
            text(
                "INSERT INTO public.one_time_tokens (id, user_id, purpose, token_hash, "
                "expires_at) VALUES (:id, :u, 'verify_email', :h, now() + interval '1 hour')"
            ),
            {"id": tid, "u": owner, "h": secrets.token_bytes(32)},
        )
    return tid


def _create_acceptance(db: Db, owner: uuid.UUID) -> uuid.UUID:
    add_user(db, owner)
    aid = uuid.uuid4()
    with db.conn("app_migrator") as conn, conn.begin():
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(owner)})
        conn.execute(
            text(
                "INSERT INTO public.policy_acceptances (id, user_id, policy_document_id) "
                "SELECT :id, :u, d.id FROM public.policy_documents d "
                "WHERE d.kind = 'terms' AND d.is_current"
            ),
            {"id": aid, "u": owner},
        )
    return aid


def _snapshot(table: str) -> Callable[[Db, uuid.UUID], object]:
    def snap(db: Db, row_id: uuid.UUID) -> object:
        found = _admin_rows(db, f"SELECT * FROM public.{table} WHERE id = '{row_id}'")  # noqa: S608
        return found[0] if found else None

    return snap


RESOURCES: dict[str, MatrixResource] = {
    "public.users": MatrixResource(
        "public.users",
        _create_user,
        _snapshot("users"),
        identity_repo.get_own_user,
        identity_repo.bump_profile_revision,
        identity_repo.get_own_user,
    ),
    "public.sessions": MatrixResource(
        "public.sessions",
        _create_session,
        _snapshot("sessions"),
        identity_repo.get_own_session,
        identity_repo.get_own_session,
        identity_repo.get_own_session,
    ),
    "public.one_time_tokens": MatrixResource(
        "public.one_time_tokens",
        _create_token,
        _snapshot("one_time_tokens"),
        identity_repo.get_own_token,
        identity_repo.get_own_token,
        identity_repo.get_own_token,
    ),
    "public.policy_acceptances": MatrixResource(
        "public.policy_acceptances",
        _create_acceptance,
        _snapshot("policy_acceptances"),
        identity_repo.get_own_acceptance,
        identity_repo.get_own_acceptance,
        identity_repo.get_own_acceptance,
    ),
}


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
