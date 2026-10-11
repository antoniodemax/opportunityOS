"""Error hierarchy and the API_SPEC 1.5 error envelope.

Messages are fixed per code and never echo input, SQL, secrets or stack traces.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from fastapi.responses import JSONResponse

STATUS_BY_CODE: dict[str, int] = {
    "BAD_REQUEST": 400,
    "UNAUTHENTICATED": 401,
    "SESSION_EXPIRED": 401,
    "REAUTH_REQUIRED": 401,
    "INVALID_CREDENTIALS": 401,
    "FORBIDDEN": 403,
    "CSRF_FAILED": 403,
    "EMAIL_NOT_VERIFIED": 403,
    "POLICY_ACCEPTANCE_REQUIRED": 403,
    "ACCOUNT_SUSPENDED": 403,
    "NOT_FOUND": 404,
    "METHOD_NOT_ALLOWED": 405,
    "CONFLICT": 409,
    "VERSION_CONFLICT": 409,
    "ALREADY_CONSUMED": 409,
    "APPROVAL_INVALIDATED": 409,
    "APPROVAL_EXPIRED": 410,
    "PRECONDITION_FAILED": 412,
    "UNSUPPORTED_MEDIA_TYPE": 415,
    "VALIDATION_ERROR": 422,
    "UNSUPPORTED_CLAIMS_UNRESOLVED": 422,
    "APPROVAL_HASH_MISMATCH": 422,
    "RATE_LIMITED": 429,
    "INTERNAL_ERROR": 500,
    "SERVICE_UNAVAILABLE": 503,
    "SOURCE_DISABLED": 503,
}

SAFE_MESSAGES: dict[str, str] = {
    "BAD_REQUEST": "The request could not be understood.",
    "UNAUTHENTICATED": "Authentication is required.",
    "SESSION_EXPIRED": "Your session has expired.",
    "REAUTH_REQUIRED": "Please confirm your password to continue.",
    "INVALID_CREDENTIALS": "The credentials provided are not valid.",
    "FORBIDDEN": "You do not have access to this resource.",
    "CSRF_FAILED": "The request was rejected.",
    "EMAIL_NOT_VERIFIED": "Email verification is required.",
    "POLICY_ACCEPTANCE_REQUIRED": "Acceptance of the current policies is required.",
    "ACCOUNT_SUSPENDED": "This account is not available.",
    "NOT_FOUND": "The requested resource was not found.",
    "METHOD_NOT_ALLOWED": "This method is not allowed for the resource.",
    "CONFLICT": "The request conflicts with the current state.",
    "VERSION_CONFLICT": "The resource was changed by another request.",
    "ALREADY_CONSUMED": "This approval has already been used.",
    "APPROVAL_INVALIDATED": "This approval is no longer valid.",
    "APPROVAL_EXPIRED": "This approval has expired.",
    "PRECONDITION_FAILED": "A precondition of the request failed.",
    "UNSUPPORTED_MEDIA_TYPE": "The content type is not supported.",
    "VALIDATION_ERROR": "The request contains invalid values.",
    "UNSUPPORTED_CLAIMS_UNRESOLVED": "Unsupported claims must be resolved first.",
    "APPROVAL_HASH_MISMATCH": "The approved content no longer matches.",
    "RATE_LIMITED": "Too many requests. Please try again later.",
    "INTERNAL_ERROR": "An internal error occurred.",
    "SERVICE_UNAVAILABLE": "The service is temporarily unavailable.",
    "SOURCE_DISABLED": "This source is currently disabled.",
}


def status_for(code: str) -> int:
    try:
        return STATUS_BY_CODE[code]
    except KeyError:
        raise ValueError(f"unknown error code: {code}") from None


@dataclass(frozen=True)
class ErrorDetail:
    field: str
    code: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"field": self.field, "code": self.code, "message": self.message}


class AppError(Exception):
    """Base for all expected API errors. Subclasses fix the code."""

    default_code = "INTERNAL_ERROR"

    def __init__(
        self,
        code: str | None = None,
        *,
        details: list[ErrorDetail] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.code = code or self.default_code
        self.status_code = status_for(self.code)
        self.details = details
        self.headers = headers or {}
        super().__init__(self.code)  # exception text is the stable code, never data

    @property
    def message(self) -> str:
        return SAFE_MESSAGES[self.code]


class BadRequest(AppError):
    default_code = "BAD_REQUEST"


class NotFound(AppError):
    default_code = "NOT_FOUND"


class Forbidden(AppError):
    default_code = "FORBIDDEN"


class Unauthenticated(AppError):
    default_code = "UNAUTHENTICATED"


class Conflict(AppError):
    default_code = "CONFLICT"


class ValidationFailed(AppError):
    default_code = "VALIDATION_ERROR"


class RateLimited(AppError):
    default_code = "RATE_LIMITED"


class ServiceUnavailable(AppError):
    default_code = "SERVICE_UNAVAILABLE"


def error_body(
    code: str, request_id: str | None, details: list[ErrorDetail] | None = None
) -> dict[str, Any]:
    error: dict[str, Any] = {
        "code": code,
        "message": SAFE_MESSAGES[code],
        "request_id": request_id,
    }
    if details:
        error["details"] = [d.as_dict() for d in details]
    return {"error": error}


def error_response(
    code: str,
    request_id: str | None,
    details: list[ErrorDetail] | None = None,
    headers: Mapping[str, str] | None = None,
    status_code: int | None = None,
) -> JSONResponse:
    """Build the envelope. ``status_code`` overrides the code's status (unmapped 4xx only)."""
    out = dict(headers or {})
    if request_id:
        out["X-Request-Id"] = request_id
    return JSONResponse(
        error_body(code, request_id, details),
        status_code=status_code or status_for(code),
        headers=out,
    )
