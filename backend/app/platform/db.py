"""Engine, sessions and the shared ``MetaData`` (P1-T03; DATABASE_SCHEMA 1, 2.1, 2.3).

Rules this module enforces for the API and the worker:

- Every unit of work runs in ONE explicit transaction (``transaction()``); there is no
  autocommit path.
- Request/job context is set only with ``SELECT set_config(name, :value, true)`` (bind
  parameter, transaction-local). ``SET``/``SET LOCAL`` with interpolated values and
  session-level ``set_config(..., false)`` are forbidden (DATABASE_SCHEMA 2.3, SEC-DB-07).
- Every connection returned to the pool is rolled back and then ``DISCARD ALL`` is run in
  autocommit (it cannot run inside a transaction block), so no session state survives
  check-in (SEC-DB-27, RK-16): session-level ``SET``s (for example a raised
  ``log_parameter_max_length_on_error``, a ``statement_timeout``) and session ``set_config``
  values return to the role defaults (``ALTER ROLE ... SET``), and session advisory locks,
  ``LISTEN`` registrations, ``WITH HOLD`` cursors (which could keep rows read under another
  user's RLS context), SQL ``PREPARE``d statements, sequence ``currval`` state and temp
  objects are dropped. ``RESET ALL`` alone resets only the parameters and was replaced after
  the RG1 review (M1).
- psycopg auto-prepare is OFF (``prepare_threshold=None``; P1-T06 finding). With it on, the
  reset left psycopg's statement cache naming statements ``DISCARD ALL`` had dropped: psycopg's
  ``rollback()`` is a no-op on an idle (committed) connection, and it clears its cache on a
  ``DISCARD ALL`` status only the first time it sees that query text on a connection. The next
  checkout then failed with 26000 and the reset itself failed once ``DISCARD ALL`` was
  auto-prepared. Without named prepared statements there is no client cache to go stale, and
  the same setting is required behind a transaction-mode pooler (B-05). Values are still sent
  as bound parameters of unnamed extended-protocol statements (server-side binding), so they
  never appear in query text (DATABASE_SCHEMA 2.5).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Engine, MetaData, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import ConnectionPoolEntry, PoolResetState

# Explicit names for every constraint and index so Alembic can diff them (DATABASE_SCHEMA 1).
NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Base(DeclarativeBase):
    """Declarative base for every model; Alembic's ``target_metadata``."""

    metadata = metadata


# Pool sizing (single small API/worker process; revisit with load tests, NFR-PERF).
POOL_SIZE = 5
MAX_OVERFLOW = 5
POOL_TIMEOUT_S = 5
CONNECT_TIMEOUT_S = 3

# Only these GUCs may be set as request/job context (DATABASE_SCHEMA 2.3, 2.5).
CONTEXT_SETTINGS: frozenset[str] = frozenset({"app.user_id", "app.session_id"})


def _reset_on_return(
    dbapi_connection: Any, _record: ConnectionPoolEntry, reset_state: PoolResetState
) -> None:
    """Pool ``reset`` hook (replaces the default rollback; ``pool_reset_on_return=None``).

    rollback ends any open or failed transaction; ``DISCARD ALL`` then runs in autocommit and
    clears every piece of session state (see the module docstring); autocommit is switched
    back off so the next checkout gets the normal transactional connection.
    """
    dbapi_connection.rollback()
    if reset_state.terminate_only:
        return
    dbapi_connection.autocommit = True
    try:
        dbapi_connection.execute("DISCARD ALL")
    finally:
        dbapi_connection.autocommit = False


def create_db_engine(
    url: str, *, pool_size: int = POOL_SIZE, max_overflow: int = MAX_OVERFLOW
) -> Engine:
    """Engine for a runtime role (``app_api`` or ``app_worker``), with reset on check-in."""
    engine = create_engine(
        url,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=POOL_TIMEOUT_S,
        pool_pre_ping=True,
        pool_reset_on_return=None,  # replaced by _reset_on_return (rollback + DISCARD ALL)
        # prepare_threshold=None: no auto-prepared statements (see the module docstring).
        connect_args={"connect_timeout": CONNECT_TIMEOUT_S, "prepare_threshold": None},
        hide_parameters=True,  # bound values never appear in exception text or logs
    )
    event.listen(engine, "reset", _reset_on_return)
    return engine


def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def set_context(session: Session, name: str, value: str | uuid.UUID) -> None:
    """Transaction-local context GUC through a bind parameter (the only permitted form)."""
    if name not in CONTEXT_SETTINGS:
        raise ValueError("unknown context setting")
    session.execute(
        text("SELECT set_config(:name, :value, true)"), {"name": name, "value": str(value)}
    )


class EarlyCommitError(RuntimeError):
    """``session.commit()`` was called inside ``transaction()`` (fail closed, SEC-DB-07)."""


_IN_UNIT = "oos_in_transaction_unit"


def _refuse_early_commit(session: Session) -> None:
    if session.info.get(_IN_UNIT):
        raise EarlyCommitError("commit() inside transaction() is not allowed")


@contextmanager
def transaction(
    factory: sessionmaker[Session],
    *,
    user_id: uuid.UUID | None = None,
    session_id: uuid.UUID | None = None,
) -> Iterator[Session]:
    """One explicit transaction: commit on success, rollback on any exception.

    The optional context is set first, inside the same transaction, so it disappears at
    commit or rollback (and the pool reset clears anything else). Calling
    ``session.commit()`` inside the block raises ``EarlyCommitError`` and rolls the unit
    back: an early commit would end the transaction-local context while the unit of work
    continues (DATABASE_SCHEMA 2.3 rule 4a).
    """
    with factory() as session:
        session.info[_IN_UNIT] = True
        event.listen(session, "before_commit", _refuse_early_commit)
        try:
            with session.begin():
                if user_id is not None:
                    set_context(session, "app.user_id", user_id)
                if session_id is not None:
                    set_context(session, "app.session_id", session_id)
                yield session
                session.info[_IN_UNIT] = False  # normal end: the context manager commits
        finally:
            session.info.pop(_IN_UNIT, None)
            event.remove(session, "before_commit", _refuse_early_commit)
