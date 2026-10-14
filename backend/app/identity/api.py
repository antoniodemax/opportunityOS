"""Identity routes (P1-T09/T10; API_SPEC EP-AUTH-01..09, EP-PRIV-06/07). Thin: validation in
schemas, work in ``app.identity.service``; every route declares its policy."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from app.identity import schemas, service
from app.identity.csrf import csrf_token
from app.identity.sessions import (
    COOKIE_NAME,
    IdentityRuntime,
    clear_session_cookie,
    runtime,
    set_session_cookie,
)
from app.platform import userlimits
from app.platform.policies import Policy, current_context, policy
from app.platform.tenancy import RequestContext

router = APIRouter()

_RT = Depends(runtime)
_CTX = Depends(current_context)


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def _require(ctx: RequestContext | None) -> RequestContext:
    if ctx is None:  # the policy dependency already refused; defensive only
        from app.platform.errors import Unauthenticated

        raise Unauthenticated()
    return ctx


def _session_out(rt: IdentityRuntime, ctx: RequestContext, me: object) -> schemas.SessionOut:
    from app.identity.repo import Me

    if not isinstance(me, Me):  # pragma: no cover - service contract
        raise TypeError("expected Me")
    return schemas.SessionOut(
        user=schemas.UserOut(
            id=me.id, email=me.email, role=me.role, email_verified=me.email_verified
        ),
        csrf_token=csrf_token(rt.settings.csrf_hmac_secret.get_secret_value(), ctx.session_id),
        email_verified=me.email_verified,
        policy_acceptance_required=ctx.policy_acceptance_required,
    )


@router.post("/auth/register", status_code=202, dependencies=[policy(Policy.PUBLIC)])
def register(
    body: schemas.RegisterIn, request: Request, response: Response, rt: IdentityRuntime = _RT
) -> schemas.Accepted:
    _no_store(response)
    out = service.register(
        rt,
        request,
        email=body.email,
        password=body.password,
        terms_version=body.terms_version,
        privacy_version=body.privacy_version,
        invite_code=body.invite_code,
    )
    return schemas.Accepted(**out)


@router.post("/auth/verify-email", status_code=204, dependencies=[policy(Policy.PUBLIC)])
def verify_email(body: schemas.TokenIn, request: Request, rt: IdentityRuntime = _RT) -> Response:
    service.verify_email(rt, request, body.token)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/auth/resend-verification", status_code=202, dependencies=[policy(Policy.PUBLIC)])
def resend_verification(
    body: schemas.EmailIn, request: Request, response: Response, rt: IdentityRuntime = _RT
) -> schemas.Accepted:
    _no_store(response)
    return schemas.Accepted(**service.resend_verification(rt, request, body.email))


@router.post("/auth/login", dependencies=[policy(Policy.PUBLIC)])
def login(
    body: schemas.LoginIn, request: Request, response: Response, rt: IdentityRuntime = _RT
) -> schemas.SessionOut:
    _no_store(response)
    result = service.login(rt, request, body.email, body.password, request.cookies.get(COOKIE_NAME))
    set_session_cookie(response, result.token)
    return _session_out(rt, result.ctx, result.me)


@router.post("/auth/logout", status_code=204, dependencies=[policy(Policy.SESSION)])
def logout(rt: IdentityRuntime = _RT, ctx: RequestContext | None = _CTX) -> Response:
    service.logout(rt, _require(ctx))
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    clear_session_cookie(response)
    return response


@router.get("/auth/session", dependencies=[policy(Policy.SESSION)])
def get_session(
    response: Response, rt: IdentityRuntime = _RT, ctx: RequestContext | None = _CTX
) -> schemas.SessionOut:
    _no_store(response)
    current = _require(ctx)
    # R-READ (API_SPEC 1.7, EP-AUTH-06), counted before the work in its own transaction.
    userlimits.enforce_for_user(
        rt.factory, rt.settings.limiter_pepper.get_secret_value(), userlimits.READ, current.user_id
    )
    return _session_out(rt, current, service.me(rt, current))


@router.post("/auth/password/forgot", status_code=202, dependencies=[policy(Policy.PUBLIC)])
def forgot_password(
    body: schemas.EmailIn, request: Request, response: Response, rt: IdentityRuntime = _RT
) -> schemas.Accepted:
    _no_store(response)
    return schemas.Accepted(**service.forgot_password(rt, request, body.email))


@router.post("/auth/password/reset", status_code=204, dependencies=[policy(Policy.PUBLIC)])
def reset_password(body: schemas.ResetIn, request: Request, rt: IdentityRuntime = _RT) -> Response:
    service.reset_password(rt, request, body.token, body.new_password)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/auth/reauth", status_code=204, dependencies=[policy(Policy.SESSION)])
def reauth(
    body: schemas.PasswordIn,
    request: Request,
    rt: IdentityRuntime = _RT,
    ctx: RequestContext | None = _CTX,
) -> Response:
    service.reauth(rt, request, _require(ctx), body.password)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/me/password", status_code=204, dependencies=[policy(Policy.VERIFIED_REAUTH)])
def change_password(
    body: schemas.NewPasswordIn, rt: IdentityRuntime = _RT, ctx: RequestContext | None = _CTX
) -> Response:
    token = service.change_password(rt, _require(ctx), body.new_password)
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    set_session_cookie(response, token)
    return response


@router.get("/policies/current", dependencies=[policy(Policy.PUBLIC)])
def policies_current(rt: IdentityRuntime = _RT) -> schemas.PoliciesOut:
    docs = service.current_policies(rt)
    return schemas.PoliciesOut(
        policies=[
            schemas.PolicyOut(
                kind=d.kind,
                version=d.version,
                effective_at=d.effective_at,
                content_hash=d.content_sha256.hex(),
                url=service.policy_page_url(d.kind, d.version),
            )
            for d in docs.values()
        ]
    )


@router.get("/policies/{kind}/{version}", dependencies=[policy(Policy.PUBLIC)])
def policy_document(kind: str, version: str, rt: IdentityRuntime = _RT) -> schemas.PolicyTextOut:
    """EP-PRIV-08: the document text for the SPA policy pages (FR-PRIV-3)."""
    doc = service.policy_text(rt, kind, version)
    return schemas.PolicyTextOut(
        kind=doc.doc.kind,
        version=doc.doc.version,
        effective_at=doc.doc.effective_at,
        is_current=doc.doc.is_current,
        content_hash=doc.doc.content_sha256.hex(),
        draft=doc.draft,
        text=doc.text,
    )


@router.post("/me/policy-acceptances", status_code=204, dependencies=[policy(Policy.SESSION)])
def accept_policies(
    body: schemas.AcceptIn, rt: IdentityRuntime = _RT, ctx: RequestContext | None = _CTX
) -> Response:
    service.accept_policies(rt, _require(ctx), body.terms_version, body.privacy_version)
    return Response(status_code=204)
