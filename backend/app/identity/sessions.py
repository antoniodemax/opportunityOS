"""Session cookie and the request-context dependency (P1-T10 acceptance 0 and 1; ADR 0003;
ARCHITECTURE 5.2 step 3, M-2, APR-T-70).

Cookie: ``__Host-session``; HttpOnly; Secure; SameSite=Lax; Path=/ (Secure is kept in dev:
browsers treat ``localhost`` as a secure context). The cookie carries an opaque 32-byte token;
only its SHA-256 is stored, by ``session_create``.

``load_context`` runs in ONE transaction, in this order: ``session_lookup`` -> build the
immutable ``RequestContext`` -> ``set_config('app.user_id'/'app.session_id', ..., true)`` from
that context -> ``session_touch(p_ctx)`` (session proof minted from the same context) -> the
policy-acceptance check (RLS-scoped). It is the only place a ``RequestContext`` is built for a
request (``app.platform.policies.current_context`` calls it); the T08 placeholder that read an
unset ``request.state`` attribute is gone.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from fastapi import Request, Response
from sqlalchemy.orm import Session, sessionmaker

from app.identity import repo
from app.identity.tokens import parse_token
from app.platform.ctxproof import Minter
from app.platform.db import set_context, transaction
from app.platform.errors import AppError, ServiceUnavailable
from app.platform.logging import log_event
from app.platform.tenancy import RequestContext, TenantScope

if TYPE_CHECKING:
    from app.identity.passwords import PasswordHasher
    from app.platform.ratelimit import Limiter
    from app.platform.settings import Settings

logger = logging.getLogger("app.identity")

COOKIE_NAME = "__Host-session"
_STATE_ATTR = "request_context"
_RESOLVED_ATTR = "request_context_resolved"


@dataclass(frozen=True)
class IdentityRuntime:
    factory: sessionmaker[Session]
    minter: Minter
    hasher: PasswordHasher
    limiter: Limiter
    settings: Settings


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(COOKIE_NAME, token, httponly=True, secure=True, samesite="lax", path="/")


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, path="/", secure=True, httponly=True, samesite="lax")


def set_principal_gucs(session: Session, ctx: RequestContext) -> None:
    """The GUCs, always from the in-memory principal (never read back)."""
    set_context(session, "app.user_id", ctx.user_id)
    set_context(session, "app.session_id", ctx.session_id)


def load_context(session: Session, token_hash: bytes, minter: Minter) -> RequestContext | None:
    """lookup -> context -> GUCs -> touch, inside the caller's transaction (APR-T-70)."""
    row = repo.session_lookup(session, token_hash)
    if row is None:
        return None
    ctx = RequestContext(
        user_id=row.user_id,
        role=row.role,
        session_id=row.session_id,
        email_verified=row.email_verified,
        reauth_at=row.reauth_at,
    )
    set_principal_gucs(session, ctx)
    if repo.session_touch(session, minter.mint("session_touch", ctx)) != "ok":
        log_event(logger, logging.ERROR, "identity.ctx_denied", error_code="CTX_INVALID")
        raise ServiceUnavailable()
    required = repo.policy_acceptance_required(session, TenantScope.of(ctx))
    return replace(ctx, policy_acceptance_required=required) if required else ctx


def runtime(request: Request) -> IdentityRuntime:
    rt = getattr(request.app.state, "identity", None)
    if not isinstance(rt, IdentityRuntime):
        raise ServiceUnavailable()
    return rt


def resolve_context(request: Request) -> RequestContext | None:
    """The request principal (cached on ``request.state``). A presented but invalid, revoked
    or expired cookie raises ``401 SESSION_EXPIRED``; no cookie returns None."""
    if getattr(request.state, _RESOLVED_ATTR, False):
        ctx = getattr(request.state, _STATE_ATTR, None)
        return ctx if isinstance(ctx, RequestContext) else None
    request.state.request_context_resolved = True
    raw = request.cookies.get(COOKIE_NAME)
    if raw is None:
        return None
    token_hash = parse_token(raw)
    if token_hash is None:
        raise AppError("SESSION_EXPIRED")
    rt = runtime(request)
    with transaction(rt.factory) as session:
        ctx = load_context(session, token_hash, rt.minter)
    if ctx is None:
        raise AppError("SESSION_EXPIRED")
    request.state.request_context = ctx
    return ctx
