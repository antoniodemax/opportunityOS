"""Jobs and matching routes (P1-T19, P1-T20; API_SPEC 6: EP-JOB-01..04, EP-MATCH-01).

Policy ``verified`` on every route (CSRF on the unsafe ones comes with the policy); every query
runs in the caller's scoped transaction (``TenantScope`` + RLS); ``Cache-Control: no-store``.
Job ids of disabled sources, tombstoned or taken-down jobs answer 404 like unknown ids.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.identity.sessions import IdentityRuntime, runtime
from app.jobs import cursor as cursor_codec
from app.jobs import service
from app.jobs.repo import JobFilters
from app.jobs.schemas import (
    COMPANY_MAX,
    COUNTRY_PATTERN,
    MAX_REPEAT,
    Q_MAX,
    SOURCE_KEY_PATTERN,
    Arrangement,
    ReportIn,
    Seniority,
    Sort,
    StateFilter,
    StateIn,
)
from app.platform import userlimits
from app.platform.errors import Unauthenticated, ValidationFailed
from app.platform.policies import Policy, current_context, policy
from app.platform.safetext import check_single
from app.platform.tenancy import RequestContext, TenantScope, scoped_transaction

router = APIRouter()

_RT = Depends(runtime)
_CTX = Depends(current_context)
_VERIFIED = [policy(Policy.VERIFIED)]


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


def _limit(rt: IdentityRuntime, ctx: RequestContext | None, limit: userlimits.UserLimit) -> None:
    """Per-user R-READ / R-SEARCH / R-WRITE (review M3), counted before the work."""
    if ctx is None:
        raise Unauthenticated()
    pepper = rt.settings.limiter_pepper.get_secret_value()
    userlimits.enforce(rt.factory, userlimits.user_key(pepper, limit, ctx.user_id), limit)


def _cursor_key(request: Request) -> bytes:
    secret = request.app.state.settings.csrf_hmac_secret.get_secret_value()
    return cursor_codec.derive_key(secret)


def filters_need_search_limit(q: str | None, sort: str) -> bool:
    """R-SEARCH applies to full-text queries and to the fit ranking (the expensive paths)."""
    return bool(q and q.strip()) or sort == "fit_desc"


@router.get("/jobs", dependencies=_VERIFIED)
def list_jobs(
    request: Request,
    response: Response,
    q: Annotated[str | None, Query(max_length=Q_MAX)] = None,
    company: Annotated[str | None, Query(max_length=COMPANY_MAX)] = None,
    work_arrangement: Annotated[list[Arrangement] | None, Query(max_length=MAX_REPEAT)] = None,
    country: Annotated[
        list[Annotated[str, Query(pattern=COUNTRY_PATTERN)]] | None, Query(max_length=MAX_REPEAT)
    ] = None,
    seniority: Seniority | None = None,
    has_salary: bool | None = None,
    posted_within_days: Annotated[int | None, Query(ge=1, le=365)] = None,
    source: Annotated[
        list[Annotated[str, Query(pattern=SOURCE_KEY_PATTERN)]] | None,
        Query(max_length=MAX_REPEAT),
    ] = None,
    state: StateFilter = "hidden_dismissed",
    include_closed: bool = False,
    sort: Sort = "posted_desc",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor: Annotated[str | None, Query(max_length=cursor_codec.MAX_CURSOR_CHARS)] = None,
    rt: IdentityRuntime = _RT,
    ctx: RequestContext | None = _CTX,
) -> dict[str, Any]:
    # R-READ on every authenticated GET; with q or sort=fit_desc R-SEARCH is counted as well,
    # so such a request consumes one hit from BOTH buckets (API_SPEC 1.7).
    _limit(rt, ctx, userlimits.READ)
    for value in (q, company):  # review M2: same rule as the SafeText type
        if value is not None:
            try:
                check_single(value)
            except ValueError as exc:
                raise ValidationFailed() from exc
    if filters_need_search_limit(q, sort):
        _limit(rt, ctx, userlimits.SEARCH)
    filters = JobFilters(
        q=(q or "").strip() or None,
        company=(company or "").strip() or None,
        work_arrangement=tuple(dict.fromkeys(work_arrangement or ())),
        country=tuple(dict.fromkeys(country or ())),
        seniority=seniority,
        has_salary=has_salary,
        posted_within_days=posted_within_days,
        source=tuple(dict.fromkeys(source or ())),
        state=state,
        include_closed=include_closed,
    )
    with _unit(rt, ctx, response) as (session, scope):
        return service.list_jobs(
            session,
            scope,
            filters,
            sort=sort,
            limit=limit,
            cursor=cursor,
            cursor_key=_cursor_key(request),
        )


@router.get("/jobs/{job_id}", dependencies=_VERIFIED)
def get_job(
    job_id: uuid.UUID,
    response: Response,
    rt: IdentityRuntime = _RT,
    ctx: RequestContext | None = _CTX,
) -> dict[str, Any]:
    _limit(rt, ctx, userlimits.READ)
    with _unit(rt, ctx, response) as (session, scope):
        return service.get_job(session, scope, job_id)


@router.get("/jobs/{job_id}/match", dependencies=_VERIFIED)
def get_match(
    job_id: uuid.UUID,
    response: Response,
    rt: IdentityRuntime = _RT,
    ctx: RequestContext | None = _CTX,
) -> dict[str, Any]:
    _limit(rt, ctx, userlimits.READ)
    with _unit(rt, ctx, response) as (session, scope):
        return service.get_match(session, scope, job_id)


@router.put("/jobs/{job_id}/state", status_code=204, dependencies=_VERIFIED)
def put_state(
    job_id: uuid.UUID,
    body: StateIn,
    rt: IdentityRuntime = _RT,
    ctx: RequestContext | None = _CTX,
) -> Response:
    _limit(rt, ctx, userlimits.WRITE)
    with _unit(rt, ctx) as (session, scope):
        service.set_state(session, scope, job_id, saved=body.saved, dismissed=body.dismissed)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/jobs/{job_id}/reports", status_code=201, dependencies=_VERIFIED)
def post_report(
    job_id: uuid.UUID,
    body: ReportIn,
    response: Response,
    rt: IdentityRuntime = _RT,
    ctx: RequestContext | None = _CTX,
) -> dict[str, Any]:
    _limit(rt, ctx, userlimits.WRITE)
    with _unit(rt, ctx, response) as (session, scope):
        return service.report_job(session, scope, job_id, body.reason, body.note)
