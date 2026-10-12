"""TenantScope and RequestContext (P1-T08 acceptance 1; ADR 0004, ARCHITECTURE 7.3)."""

from __future__ import annotations

import dataclasses
import uuid

import pytest
from app.platform.tenancy import RequestContext, TenantScope, owned_by
from sqlalchemy import Column, MetaData, Table, Uuid, select


def _ctx(**overrides: object) -> RequestContext:
    values: dict[str, object] = {
        "user_id": uuid.uuid4(),
        "role": "user",
        "session_id": uuid.uuid4(),
        "email_verified": True,
        "reauth_at": None,
    }
    values.update(overrides)
    return RequestContext(**values)  # type: ignore[arg-type]


def test_scope_comes_from_request_context() -> None:
    ctx = _ctx()
    scope = TenantScope.of(ctx)
    assert scope.user_id == ctx.user_id
    assert scope.session_id == ctx.session_id


def test_scope_cannot_be_constructed_directly() -> None:
    with pytest.raises(TypeError):
        TenantScope(uuid.uuid4(), uuid.uuid4())  # type: ignore[arg-type]


def test_scope_of_refuses_anything_but_a_request_context() -> None:
    with pytest.raises(TypeError):
        TenantScope.of(uuid.uuid4())  # type: ignore[arg-type]


def test_scope_and_context_are_immutable() -> None:
    ctx = _ctx()
    scope = TenantScope.of(ctx)
    with pytest.raises(AttributeError):
        scope.user_id = uuid.uuid4()  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        ctx.user_id = uuid.uuid4()  # type: ignore[misc]


_T = Table("t", MetaData(), Column("id", Uuid), Column("user_id", Uuid))


def test_owned_by_filters_on_the_scope_user() -> None:
    scope = TenantScope.of(_ctx())
    stmt = select(_T).where(owned_by(_T.c.user_id, scope))
    compiled = stmt.compile()
    assert "t.user_id = :user_id_1" in str(compiled)
    assert compiled.params["user_id_1"] == scope.user_id


def test_owned_by_requires_a_scope() -> None:
    with pytest.raises(TypeError):
        owned_by(_T.c.user_id, uuid.uuid4())  # type: ignore[arg-type]
