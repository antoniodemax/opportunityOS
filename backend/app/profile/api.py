"""Profile routes (P1-T12; API_SPEC 5, EP-PROF-01..06). Policy ``verified`` on every route;
every query is scoped to the caller (``TenantScope`` + RLS); others' ids answer 404.

The six collections get explicit routes (``/me/profile/skills`` ...) generated from one
factory, so each has its own typed request/response model in the OpenAPI document; an unknown
collection is an unmatched path (404). This module deliberately does not use
``from __future__ import annotations``: FastAPI reads the factory's local model types from the
real annotations.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.identity.sessions import IdentityRuntime, runtime
from app.platform import userlimits
from app.platform.errors import Unauthenticated
from app.platform.policies import Policy, current_context, policy
from app.platform.tenancy import RequestContext, TenantScope, scoped_transaction
from app.profile import service
from app.profile.schemas import (
    COLLECTIONS,
    IN_MODELS,
    OUT_MODELS,
    PATCH_MODELS,
    PreferencesPatch,
    ProfileOut,
)

router = APIRouter()

_RT = Depends(runtime)
_CTX = Depends(current_context)
_VERIFIED = [policy(Policy.VERIFIED)]


def _user_limit(
    rt: IdentityRuntime, ctx: RequestContext | None, limit: userlimits.UserLimit
) -> None:
    """Per-user limit, counted before the work in its own transaction (review M3)."""
    if ctx is None:
        raise Unauthenticated()
    pepper = rt.settings.limiter_pepper.get_secret_value()
    userlimits.enforce(rt.factory, userlimits.user_key(pepper, limit, ctx.user_id), limit)


def _write_limit(rt: IdentityRuntime, ctx: RequestContext | None) -> None:
    """R-WRITE per user (API_SPEC 1.7)."""
    _user_limit(rt, ctx, userlimits.WRITE)


def _read_limit(rt: IdentityRuntime, ctx: RequestContext | None) -> None:
    """R-READ per user (API_SPEC 1.7): every authenticated GET."""
    _user_limit(rt, ctx, userlimits.READ)


@contextmanager
def _unit(
    rt: IdentityRuntime, ctx: RequestContext | None, response: Response | None = None
) -> Iterator[tuple[Session, TenantScope]]:
    if ctx is None:  # the policy dependency already refused; defensive only
        raise Unauthenticated()
    if response is not None:
        response.headers["Cache-Control"] = "no-store"
    scope = TenantScope.of(ctx)
    with scoped_transaction(rt.factory, scope) as session:
        yield session, scope


@router.get("/me/profile", dependencies=_VERIFIED)
def get_profile(
    response: Response, rt: IdentityRuntime = _RT, ctx: RequestContext | None = _CTX
) -> ProfileOut:
    _read_limit(rt, ctx)
    with _unit(rt, ctx, response) as (session, scope):
        return service.get_profile(session, scope)


@router.patch("/me/profile", dependencies=_VERIFIED)
def patch_profile(
    body: PreferencesPatch,
    response: Response,
    rt: IdentityRuntime = _RT,
    ctx: RequestContext | None = _CTX,
) -> ProfileOut:
    _write_limit(rt, ctx)
    with _unit(rt, ctx, response) as (session, scope):
        return service.update_preferences(session, scope, body)


def _register(collection: str) -> None:
    in_model: Any = IN_MODELS[collection]
    patch_model: Any = PATCH_MODELS[collection]
    out_model: Any = OUT_MODELS[collection]
    base = f"/me/profile/{collection}"

    def list_facts(
        response: Response, rt: IdentityRuntime = _RT, ctx: RequestContext | None = _CTX
    ) -> list[BaseModel]:
        _read_limit(rt, ctx)
        with _unit(rt, ctx, response) as (session, scope):
            return service.list_facts(session, scope, collection)

    def create_fact(
        body: in_model,
        response: Response,
        rt: IdentityRuntime = _RT,
        ctx: RequestContext | None = _CTX,
    ) -> Any:
        _write_limit(rt, ctx)
        with _unit(rt, ctx, response) as (session, scope):
            return service.create_fact(session, scope, collection, body)

    def update_fact(
        fact_id: uuid.UUID,
        body: patch_model,
        response: Response,
        rt: IdentityRuntime = _RT,
        ctx: RequestContext | None = _CTX,
    ) -> Any:
        _write_limit(rt, ctx)
        with _unit(rt, ctx, response) as (session, scope):
            return service.update_fact(session, scope, collection, fact_id, body)

    def delete_fact(
        fact_id: uuid.UUID, rt: IdentityRuntime = _RT, ctx: RequestContext | None = _CTX
    ) -> Response:
        _write_limit(rt, ctx)
        with _unit(rt, ctx) as (session, scope):
            service.delete_fact(session, scope, collection, fact_id)
        return Response(status_code=204, headers={"Cache-Control": "no-store"})

    for fn in (list_facts, create_fact, update_fact, delete_fact):
        fn.__name__ = f"{fn.__name__}_{collection}"
    router.add_api_route(
        base,
        list_facts,
        methods=["GET"],
        dependencies=_VERIFIED,
        response_model=list[out_model],
    )
    router.add_api_route(
        base,
        create_fact,
        methods=["POST"],
        status_code=201,
        dependencies=_VERIFIED,
        response_model=out_model,
    )
    router.add_api_route(
        f"{base}/{{fact_id}}",
        update_fact,
        methods=["PATCH"],
        dependencies=_VERIFIED,
        response_model=out_model,
    )
    router.add_api_route(
        f"{base}/{{fact_id}}",
        delete_fact,
        methods=["DELETE"],
        status_code=204,
        dependencies=_VERIFIED,
    )


for _collection in COLLECTIONS:
    _register(_collection)
