"""Request principal and tenant scope (P1-T08; ADR 0004 item 1, ARCHITECTURE 6.6 and 7.3).

``RequestContext`` is the immutable principal built from the ``session_lookup`` result
(P1-T10). ``TenantScope`` is the only way repository code learns whose rows it may touch, and
it can be obtained ONLY from a ``RequestContext`` (``TenantScope.of(ctx)``); direct
construction raises ``TypeError``. Repository functions on user-owned tables take
``scope: TenantScope`` (lint: tests/security/test_repo_scope_lint.py) and filter with
``owned_by``; ``scoped_transaction`` sets the RLS backstop from the same scope.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import ColumnElement
from sqlalchemy.orm import Session, sessionmaker

from app.platform.db import transaction


@dataclass(frozen=True, slots=True)
class RequestContext:
    """Authenticated principal for one request (never re-read from a GUC or the database)."""

    user_id: uuid.UUID
    role: str
    session_id: uuid.UUID
    email_verified: bool
    reauth_at: datetime | None
    policy_acceptance_required: bool = False


_KEY: Final = object()


class TenantScope:
    """The owner a repository call is restricted to. Obtain with ``TenantScope.of(ctx)``."""

    __slots__ = ("_session_id", "_user_id")

    _user_id: uuid.UUID
    _session_id: uuid.UUID

    def __init__(self, key: object, ctx: RequestContext) -> None:
        if key is not _KEY or not isinstance(ctx, RequestContext):
            raise TypeError("TenantScope is only constructible from a RequestContext")
        object.__setattr__(self, "_user_id", ctx.user_id)
        object.__setattr__(self, "_session_id", ctx.session_id)

    @classmethod
    def of(cls, ctx: RequestContext) -> TenantScope:
        if not isinstance(ctx, RequestContext):
            raise TypeError("TenantScope is only constructible from a RequestContext")
        return cls(_KEY, ctx)

    @property
    def user_id(self) -> uuid.UUID:
        return self._user_id

    @property
    def session_id(self) -> uuid.UUID:
        return self._session_id

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("TenantScope is immutable")

    def __repr__(self) -> str:
        return "TenantScope(<redacted>)"


def owned_by(owner_column: Any, scope: TenantScope) -> ColumnElement[bool]:
    """``owner_column = scope.user_id`` (the application-layer tenant filter)."""
    if not isinstance(scope, TenantScope):
        raise TypeError("owned_by requires a TenantScope")
    clause: ColumnElement[bool] = owner_column == scope.user_id
    return clause


@contextmanager
def scoped_transaction(factory: sessionmaker[Session], scope: TenantScope) -> Iterator[Session]:
    """One explicit transaction with ``app.user_id``/``app.session_id`` set from the scope."""
    if not isinstance(scope, TenantScope):
        raise TypeError("scoped_transaction requires a TenantScope")
    with transaction(factory, user_id=scope.user_id, session_id=scope.session_id) as session:
        yield session
