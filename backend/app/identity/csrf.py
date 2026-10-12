"""CSRF and origin checks (P1-T10 acceptance 4; API_SPEC 1.3, FR-AUTH-5, ADR 0003).

Unsafe methods (POST/PUT/PATCH/DELETE) are refused with ``403 CSRF_FAILED`` when
``Sec-Fetch-Site: cross-site``; or when ``Origin`` (else ``Referer``'s origin) is missing,
``null`` or not allowlisted (missing headers are never treated as same-origin); or, on
authenticated routes, when ``X-CSRF-Token`` is missing or differs from HMAC-SHA256(session id);
unauthenticated unsafe endpoints additionally require ``Content-Type: application/json`` (a
cross-origin HTML form cannot send it without a preflight). Enforced from the route-policy
dependency, so every route that declares a policy gets it.
"""

from __future__ import annotations

import hashlib
import hmac
import uuid
from typing import Final
from urllib.parse import urlsplit

from fastapi import Request

from app.platform.errors import AppError

UNSAFE_METHODS: Final = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def csrf_token(secret: str, session_id: uuid.UUID) -> str:
    return hmac.new(
        secret.encode(), b"csrf:" + str(session_id).encode(), hashlib.sha256
    ).hexdigest()


def _origin_of(value: str) -> str | None:
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}".lower()


def request_origin(request: Request) -> str | None:
    origin = request.headers.get("origin")
    if origin is not None:
        return None if origin.strip().lower() == "null" else _origin_of(origin)
    referer = request.headers.get("referer")
    return _origin_of(referer) if referer else None


def check_origin(request: Request, *, allowed_origins: frozenset[str]) -> None:
    """Fetch-Metadata + Origin/Referer part; needs no session, so it runs BEFORE the session
    lookup and ``session_touch`` (RG2 L6): a cross-origin request never slides a session."""
    if request.method.upper() not in UNSAFE_METHODS:
        return
    if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
        raise AppError("CSRF_FAILED")
    origin = request_origin(request)
    if origin is None or origin not in {o.lower() for o in allowed_origins}:
        raise AppError("CSRF_FAILED")


def check_unsafe_request(
    request: Request,
    *,
    allowed_origins: frozenset[str],
    authenticated_session: uuid.UUID | None,
    secret: str,
) -> None:
    if request.method.upper() not in UNSAFE_METHODS:
        return
    check_origin(request, allowed_origins=allowed_origins)
    if authenticated_session is None:
        content_type = request.headers.get("content-type", "")
        if content_type.split(";")[0].strip().lower() != "application/json":
            raise AppError("CSRF_FAILED")
        return
    presented = request.headers.get("x-csrf-token", "")
    expected = csrf_token(secret, authenticated_session)
    if not hmac.compare_digest(presented.encode(), expected.encode()):
        raise AppError("CSRF_FAILED")
