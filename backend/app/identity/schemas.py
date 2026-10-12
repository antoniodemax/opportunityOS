"""Request/response models for the identity routes (API_SPEC EP-AUTH-01..09, EP-PRIV-06/07)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

_STRICT = ConfigDict(extra="forbid", str_max_length=512)


class RegisterIn(BaseModel):
    model_config = _STRICT
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=1, max_length=256)
    terms_version: str = Field(min_length=1, max_length=32)
    privacy_version: str = Field(min_length=1, max_length=32)
    invite_code: str | None = Field(default=None, max_length=64)


class TokenIn(BaseModel):
    model_config = _STRICT
    token: str = Field(min_length=1, max_length=128)


class EmailIn(BaseModel):
    model_config = _STRICT
    email: str = Field(min_length=3, max_length=254)


class LoginIn(BaseModel):
    model_config = _STRICT
    email: str = Field(min_length=3, max_length=254)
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


class PoliciesOut(BaseModel):
    policies: list[PolicyOut]
