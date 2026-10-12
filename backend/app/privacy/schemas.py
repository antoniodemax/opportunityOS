"""Privacy request/response bodies (P1-T21; API_SPEC EP-PRIV-04/05/06)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class DeletionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: Literal["DELETE"]


class DeletionOut(BaseModel):
    status: Literal["queued"]
    expected_by: datetime


class DeletionStatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(max_length=128)


class DeletionStatusOut(BaseModel):
    status: Literal["queued", "purging", "completed", "cancelled"]


class AcceptanceOut(BaseModel):
    kind: str
    version: str
    content_hash: str
    accepted_at: datetime


class AcceptancesOut(BaseModel):
    items: list[AcceptanceOut]
