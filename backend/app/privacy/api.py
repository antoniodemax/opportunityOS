"""Privacy routes (P1-T21; API_SPEC EP-PRIV-03/04/05/06). Thin; every route declares a policy."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse

from app.identity.sessions import IdentityRuntime, clear_session_cookie, runtime
from app.platform import userlimits
from app.platform.errors import Unauthenticated
from app.platform.policies import Policy, current_context, policy
from app.platform.tenancy import RequestContext
from app.privacy import schemas, service

router = APIRouter()

_RT = Depends(runtime)
_CTX = Depends(current_context)


def _require(ctx: RequestContext | None) -> RequestContext:
    if ctx is None:  # the policy dependency already refused; defensive only
        raise Unauthenticated()
    return ctx


@router.get("/me/export", dependencies=[policy(Policy.VERIFIED_REAUTH)])
def export(
    request: Request, rt: IdentityRuntime = _RT, ctx: RequestContext | None = _CTX
) -> StreamingResponse:
    service.require_same_origin(request)
    body = service.export(rt, _require(ctx))
    return StreamingResponse(
        body,
        media_type="application/json",
        headers={
            "Content-Disposition": 'attachment; filename="opportunity-os-export.json"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/me/deletion", status_code=202, dependencies=[policy(Policy.VERIFIED_REAUTH)])
def request_deletion(
    body: schemas.DeletionIn,
    response: Response,
    rt: IdentityRuntime = _RT,
    ctx: RequestContext | None = _CTX,
) -> schemas.DeletionOut:
    expected_by = service.request_deletion(rt, _require(ctx))
    response.headers["Cache-Control"] = "no-store"
    clear_session_cookie(response)  # every session was revoked in the same transaction
    return schemas.DeletionOut(status="queued", expected_by=expected_by)


@router.post("/me/deletion-status", dependencies=[policy(Policy.PUBLIC)])
def deletion_status(
    body: schemas.DeletionStatusIn,
    request: Request,
    response: Response,
    rt: IdentityRuntime = _RT,
) -> schemas.DeletionStatusOut:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    status = service.deletion_status(rt, request, body.token)
    return schemas.DeletionStatusOut(status=status)


@router.get("/me/policy-acceptances", dependencies=[policy(Policy.VERIFIED)])
def policy_acceptances(
    response: Response, rt: IdentityRuntime = _RT, ctx: RequestContext | None = _CTX
) -> schemas.AcceptancesOut:
    response.headers["Cache-Control"] = "no-store"
    current = _require(ctx)
    # R-READ (API_SPEC 1.7, EP-PRIV-06). GET /me/export is governed by R-EXPORT instead.
    userlimits.enforce_for_user(
        rt.factory, rt.settings.limiter_pepper.get_secret_value(), userlimits.READ, current.user_id
    )
    items = service.acceptance_history(rt, current)
    return schemas.AcceptancesOut(items=[schemas.AcceptanceOut(**i) for i in items])
