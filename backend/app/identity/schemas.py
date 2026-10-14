"""Request/response models for the identity routes (API_SPEC EP-AUTH-01..09, EP-PRIV-06/07)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.platform.safetext import REFUSED_CLASS

_STRICT = ConfigDict(extra="forbid", str_max_length=512)
# One address shape for every email input: no whitespace, NUL or other control characters
# (RG2 M5); a violation is 422 before any limiter or database call. The refused set matches
# app.platform.safetext: C0, DEL, C1, the bidi embedding/override/isolate characters and the
# zero-width/bidi marks U+200B-200F, U+061C, U+2060, U+FEFF (RG5 L4).
_CTL = REFUSED_CLASS
EMAIL_PATTERN = rf"^[^@\s{_CTL}]+@[^@\s{_CTL}]+\.[^@\s{_CTL}]+$"


class RegisterIn(BaseModel):
    model_config = _STRICT
    email: str = Field(min_length=3, max_length=254, pattern=EMAIL_PATTERN)
    password: str = Field(min_length=1, max_length=256)
    terms_version: str = Field(min_length=1, max_length=32)
    privacy_version: str = Field(min_length=1, max_length=32)
    invite_code: str | None = Field(default=None, max_length=64)


class TokenIn(BaseModel):
    model_config = _STRICT
    token: str = Field(min_length=1, max_length=128)


class EmailIn(BaseModel):
    model_config = _STRICT
    email: str = Field(min_length=3, max_length=254, pattern=EMAIL_PATTERN)


class LoginIn(BaseModel):
    model_config = _STRICT
    email: str = Field(min_length=3, max_length=254, pattern=EMAIL_PATTERN)
    password: str = Field(min_length=1, max_length=256)


class ResetIn(BaseModel):
    model_config = _STRICT
    token: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=256)


class PasswordIn(BaseModel):
    model_config = _STRICT
    password: str = Field(min_length=1, max_length=256)


class NewPasswordIn(BaseModel):
    model_config = _STRICT
    new_password: str = Field(min_length=1, max_length=256)


class AcceptIn(BaseModel):
    model_config = _STRICT
    terms_version: str = Field(min_length=1, max_length=32)
    privacy_version: str = Field(min_length=1, max_length=32)


class Accepted(BaseModel):
    status: str


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    role: str
    email_verified: bool


class SessionOut(BaseModel):
    user: UserOut
    csrf_token: str
    email_verified: bool
    policy_acceptance_required: bool


class PolicyOut(BaseModel):
    kind: str
    version: str
    effective_at: datetime
    content_hash: str  # lowercase hex SHA-256 of the exact document bytes
    url: str  # app-relative SPA route that renders the document


class PolicyTextOut(BaseModel):
    """EP-PRIV-08: plain text (Markdown source), rendered by the SPA as text, never HTML."""

    kind: str
    version: str
    effective_at: datetime
    is_current: bool
    content_hash: str
    draft: bool
    text: str


class PoliciesOut(BaseModel):
    policies: list[PolicyOut]
