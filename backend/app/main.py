"""Application factory. Business routes live under /api/v1; ops routes at the root."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from typing import Any, cast

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.platform import context
from app.platform.db import create_db_engine, session_factory
from app.platform.errors import AppError, ErrorDetail, error_response
from app.platform.logging import configure_logging
from app.platform.middleware import RequestContextMiddleware
from app.platform.migrate import ReadinessProbe, database_ready
from app.platform.policies import Policy, policy
from app.platform.security_headers import SecurityHeadersMiddleware
from app.platform.settings import Settings, load_settings

# Framework/library HTTPExceptions: keep the 4xx status, map it to a stable code.
_HTTP_CODE_BY_STATUS = {
    400: "BAD_REQUEST",
    401: "UNAUTHENTICATED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    412: "PRECONDITION_FAILED",
    415: "UNSUPPORTED_MEDIA_TYPE",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
    503: "SERVICE_UNAVAILABLE",
}

# details[].field is a request-shape path, never free text: anything else becomes "body".
_SAFE_FIELD = re.compile(r"[A-Za-z0-9_.\[\]-]+")
_MAX_FIELD_LEN = 64


async def _app_error_handler(_: Request, exc: Exception) -> Response:
    exc = cast(AppError, exc)
    return error_response(exc.code, context.get_request_id(), exc.details, exc.headers)


async def _http_exception_handler(_: Request, exc: Exception) -> Response:
    exc = cast(StarletteHTTPException, exc)
    status = exc.status_code
    code = _HTTP_CODE_BY_STATUS.get(status)
    status_override: int | None = None
    if code is None:
        if 400 <= status < 500:
            code, status_override = "BAD_REQUEST", status
        else:
            code = "INTERNAL_ERROR"
    # exc.detail is never echoed; exc.headers (Allow, Retry-After, WWW-Authenticate) are kept.
    return error_response(
        code, context.get_request_id(), headers=exc.headers, status_code=status_override
    )


def _safe_field(loc: tuple[int | str, ...]) -> str:
    field = ".".join(str(p) for p in loc[1:]) or str(loc[0])
    if not _SAFE_FIELD.fullmatch(field):
        return "body"
    return field[:_MAX_FIELD_LEN]


async def _validation_handler(_: Request, exc: Exception) -> Response:
    exc = cast(RequestValidationError, exc)
    errors = exc.errors()
    if any(e.get("type") == "json_invalid" for e in errors):
        return error_response("BAD_REQUEST", context.get_request_id())
    details = [
        ErrorDetail(
            field=_safe_field(tuple(e["loc"])),
            code=str(e["type"]),
            message="Invalid value.",  # never echo the offending input
        )
        for e in errors
    ]
    return error_response("VALIDATION_ERROR", context.get_request_id(), details)


def _registration_mode(app: FastAPI) -> str:
    rt = getattr(app.state, "identity", None)
    if rt is None:
        return "closed"
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError

    from app.platform.db import transaction

    try:
        with transaction(rt.factory) as session:
            mode = session.execute(
                text("SELECT registration_mode FROM public.system_settings WHERE id")
            ).scalar_one_or_none()
    except SQLAlchemyError:
        return "closed"
    return str(mode) if mode in ("closed", "invite_only", "open") else "closed"


def _catalog_features(app: FastAPI) -> tuple[list[str], dict[str, str] | None]:
    """EP-META-01 ``sources`` (enabled register keys) and ``policy_versions`` (current
    terms/privacy). Constant shape: unknown (no database / unreadable) is ``[]`` and ``None``."""
    rt = getattr(app.state, "identity", None)
    if rt is None:
        return [], None
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError

    from app.platform.db import transaction

    try:
        with transaction(rt.factory) as session:
            keys = [
                str(k)
                for k in session.execute(
                    text("SELECT key FROM public.sources WHERE enabled ORDER BY key")
                ).scalars()
            ]
            rows = session.execute(
                text("SELECT kind, version FROM public.policy_documents WHERE is_current")
            ).all()
    except SQLAlchemyError:
        return [], None
    versions = {str(kind): str(version) for kind, version in rows}
    if set(versions) != {"terms", "privacy"}:
        return keys, None
    return keys, versions


def create_app(settings: Settings | None = None) -> FastAPI:
    configure_logging()  # structured handler first, so settings warnings are formatted
    settings = settings or load_settings()
    configure_logging(settings.log_level)

    # Runtime role engine (app_api). Creating it does not connect; the pool resets every
    # connection on check-in (app.platform.db). None until DATABASE_URL is configured.
    engine = (
        create_db_engine(settings.database_url.get_secret_value())
        if settings.database_url is not None
        else None
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        if engine is not None:
            engine.dispose()

    app = FastAPI(
        lifespan=lifespan,
        title="Opportunity OS API",
        debug=False,  # never honour DEBUG for tracebacks in responses
        docs_url="/docs" if settings.is_local else None,
        redoc_url="/redoc" if settings.is_local else None,
        openapi_url="/openapi.json" if settings.is_local else None,
    )
    app.state.settings = settings
    app.state.db_engine = engine
    if engine is not None:
        from app.identity.passwords import PasswordHasher
        from app.identity.sessions import IdentityRuntime
        from app.platform.ctxproof import Minter
        from app.platform.ratelimit import Limiter

        app.state.identity = IdentityRuntime(
            factory=session_factory(engine),
            minter=Minter(settings.k_gate_current.get_secret_value()),
            hasher=PasswordHasher(settings.password_hash_concurrency),
            limiter=Limiter(settings.limiter_pepper.get_secret_value()),
            settings=settings,
        )
    readiness = ReadinessProbe(  # result cached for READINESS_TTL_S (1.5 s)
        engine,
        check=partial(database_ready, allow_db_ahead=settings.readyz_allow_db_ahead),
    )

    app.add_exception_handler(AppError, _app_error_handler)
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_handler)
    app.add_middleware(
        RequestContextMiddleware, edge_secret=settings.trusted_proxy_secret.get_secret_value()
    )
    # Added last = outermost: also covers the context middleware's last-resort 500 (P1-T26).
    app.add_middleware(
        SecurityHeadersMiddleware,
        hsts=not settings.is_local,
        csp_exempt_paths=("/docs", "/docs/oauth2-redirect", "/redoc") if settings.is_local else (),
    )

    # async: never waits for a worker thread, so an Argon2 burst cannot starve it (SEC-AUTH-09).
    @app.get("/healthz", include_in_schema=False, dependencies=[policy(Policy.PUBLIC)])
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False, dependencies=[policy(Policy.PUBLIC)])
    def readyz() -> JSONResponse:
        # EP-OPS-02: database reachable AND alembic_version equals the shipped head.
        # Body is only ok/not_ready; causes are logged as events, never returned.
        if readiness.ready():
            return JSONResponse({"status": "ok"})
        return JSONResponse({"status": "not_ready"}, status_code=503)

    # Every route declares exactly one policy (API_SPEC 2; tests/security/test_route_policies.py).
    api_v1 = APIRouter(prefix="/api/v1")

    @api_v1.get("/meta/features", dependencies=[policy(Policy.PUBLIC)])
    def meta_features(response: Response) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        features: dict[str, Any] = {
            # RG2 L4: the database row is the source of truth (user_register enforces it); the
            # env value is ignored here. Unknown (no database / unreadable) reports "closed".
            "registration_mode": _registration_mode(app),
            "email": settings.email_configured,
            "admin_api": settings.admin_api_enabled,
            "ai": False,  # no Phase 1 feature uses an AI key
        }
        features["sources"], features["policy_versions"] = _catalog_features(app)
        if settings.app_env != "production":
            # Per-IP limits apply only when the edge's X-Edge-Auth header can be verified
            # (TRUSTED_PROXY_SECRET, API_SPEC 1.7). Not advertised in production.
            features["ip_limits"] = settings.ip_limits_enabled
        return features

    from app.identity.api import router as identity_router

    api_v1.include_router(identity_router)
    from app.profile.api import router as profile_router

    api_v1.include_router(profile_router)
    from app.jobs.api import router as jobs_router

    api_v1.include_router(jobs_router)
    from app.privacy.api import router as privacy_router

    api_v1.include_router(privacy_router)
    app.include_router(api_v1)
    return app
