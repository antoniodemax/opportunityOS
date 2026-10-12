"""Route policies (P1-T08; API_SPEC 2, NFR-SEC-1.1, FR-AUTH-2.1, D8).

Every route declares exactly one policy with ``dependencies=[policy(Policy.X)]``; the
route-enumeration test (tests/security/test_route_policies.py) fails otherwise. Failures use
the API_SPEC 2 codes: no principal 401 ``UNAUTHENTICATED``; unverified 403
``EMAIL_NOT_VERIFIED``; policies not accepted 403 ``POLICY_ACCEPTANCE_REQUIRED``; missing or
stale re-auth 401 ``REAUTH_REQUIRED``; not an admin 403 ``FORBIDDEN``. Admin routes answer
404 ``NOT_FOUND`` (as if unmounted) while ``ADMIN_API_ENABLED`` is off, the default in staging
and production (D8); they stay registered so the enumeration still covers them.

``current_context`` is the principal source: the session dependency
(``app.identity.sessions.resolve_context``, P1-T10) runs ``session_lookup`` -> RequestContext ->
GUCs -> ``session_touch`` in one transaction and caches the context on ``request.state``. Public
routes never trigger a lookup.

CSRF (P1-T10 acceptance 4, API_SPEC 1.3) is enforced here too, so every route that declares a
policy gets it: unsafe methods need an allowlisted Origin/Referer and no cross-site
Fetch-Metadata; authenticated routes also need ``X-CSRF-Token``; public ones JSON content type.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Final

from fastapi import Depends, Request
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, RouteContext, iter_route_contexts

from app.platform.errors import AppError, Forbidden, NotFound, Unauthenticated
from app.platform.tenancy import RequestContext

REAUTH_WINDOW: Final = timedelta(minutes=5)  # API_SPEC 1 "Re-auth"
ADMIN_ROLE: Final = "admin"

# Framework routes that are not APIRoutes: FastAPI's docs, mounted only in local/test.
FRAMEWORK_PUBLIC_PATHS: Final = frozenset(
    {"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}
)


class Policy(StrEnum):
    PUBLIC = "public"
    SESSION = "session"
    VERIFIED = "verified"
    VERIFIED_REAUTH = "verified_reauth"
    ADMIN = "admin"
    ADMIN_REAUTH = "admin_reauth"


_ATTR: Final = "__route_policy__"


def current_context(request: Request) -> RequestContext | None:
    from app.identity.sessions import resolve_context

    return resolve_context(request)


def origin_guard(request: Request) -> None:
    """CSRF origin/Fetch-Metadata check, declared before ``current_context`` (RG2 L6)."""
    from app.identity.csrf import check_origin

    check_origin(request, allowed_origins=request.app.state.settings.origins)


def _csrf(request: Request, ctx: RequestContext | None) -> None:
    from app.identity.csrf import check_unsafe_request

    settings = request.app.state.settings
    check_unsafe_request(
        request,
        allowed_origins=settings.origins,
        authenticated_session=None if ctx is None else ctx.session_id,
        secret=settings.csrf_hmac_secret.get_secret_value(),
    )


def _now() -> datetime:
    return datetime.now(UTC)


def _require_verified(ctx: RequestContext | None) -> RequestContext:
    if ctx is None:
        raise Unauthenticated()
    if not ctx.email_verified:
        raise AppError("EMAIL_NOT_VERIFIED")
    if ctx.policy_acceptance_required:
        raise AppError("POLICY_ACCEPTANCE_REQUIRED")
    return ctx


def _require_reauth(ctx: RequestContext) -> None:
    if ctx.reauth_at is None or _now() - ctx.reauth_at > REAUTH_WINDOW:
        raise AppError("REAUTH_REQUIRED")


def _check(p: Policy, request: Request, ctx: RequestContext | None) -> None:
    if p is Policy.PUBLIC:
        _csrf(request, None)
        return
    if (
        p in (Policy.ADMIN, Policy.ADMIN_REAUTH)
        and not request.app.state.settings.admin_api_enabled
    ):
        raise NotFound()
    if ctx is not None:
        _csrf(request, ctx)
    if p is Policy.SESSION:
        if ctx is None:
            raise Unauthenticated()
        return
    verified = _require_verified(ctx)
    if p in (Policy.ADMIN, Policy.ADMIN_REAUTH) and verified.role != ADMIN_ROLE:
        raise Forbidden()
    if p in (Policy.VERIFIED_REAUTH, Policy.ADMIN_REAUTH):
        _require_reauth(verified)


def _make_dependency(p: Policy) -> Callable[..., None]:
    def enforce_public(request: Request) -> None:
        _check(p, request, None)

    def enforce(
        request: Request,
        _origin: None = Depends(origin_guard),
        ctx: RequestContext | None = Depends(current_context),  # noqa: B008
    ) -> None:
        _check(p, request, ctx)

    # Public routes never trigger a session lookup (no context dependency at all).
    chosen: Callable[..., None] = enforce_public if p is Policy.PUBLIC else enforce
    setattr(chosen, _ATTR, p)
    chosen.__name__ = f"policy_{p.value}"
    return chosen


_DEPENDENCIES: Final = {p: _make_dependency(p) for p in Policy}


def policy(p: Policy) -> Any:
    """``dependencies=[policy(Policy.VERIFIED)]`` on a route or router."""
    return Depends(_DEPENDENCIES[p])


def _declared(dependant: Dependant) -> Iterable[Policy]:
    for dep in dependant.dependencies:
        declared = getattr(dep.call, _ATTR, None)
        if isinstance(declared, Policy):
            yield declared
        yield from _declared(dep)


def iter_routes(app: Any) -> list[RouteContext]:
    """Every effective route, with routers flattened (FastAPI's public ``iter_route_contexts``).

    The effective route carries the dependencies of every enclosing router, so a policy
    declared on a router counts for its routes.
    """
    return list(iter_route_contexts(app.routes))


def route_policy(route: RouteContext) -> Policy | None:
    """The single policy a route declares; None when it declares none or several."""
    if not isinstance(route.original_route, APIRoute):
        return None
    found = set(_declared(route.dependant))
    return found.pop() if len(found) == 1 else None


def undeclared_routes(app: Any) -> list[str]:
    """``"METHODS path"`` for every route without exactly one declared policy."""
    problems: list[str] = []
    for route in iter_routes(app):
        path = route.path or repr(route.original_route)
        if not isinstance(route.original_route, APIRoute):
            if path not in FRAMEWORK_PUBLIC_PATHS:
                problems.append(f"* {path}")
            continue
        if route_policy(route) is None:
            problems.append(f"{','.join(sorted(route.methods or ()))} {path}")
    return problems
