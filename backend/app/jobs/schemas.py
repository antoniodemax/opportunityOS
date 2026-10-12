"""Request models for the jobs API (P1-T19; API_SPEC 6, 1.4). ``extra=forbid`` everywhere;
closed enums; fixed allowlists for every filter and sort key."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.platform.safetext import SafeMultiline

Arrangement = Literal[
    "worldwide_remote", "country_remote", "remote_region_unstated", "hybrid", "onsite", "unknown"
]
Seniority = Literal["intern", "junior", "mid", "senior", "lead", "principal", "executive"]
StateFilter = Literal["all", "saved", "dismissed", "hidden_dismissed"]
Sort = Literal["posted_desc", "fit_desc"]
ReportReason = Literal["expired", "inaccurate", "spam", "offensive", "other"]

Q_MAX = 200
COMPANY_MAX = 200
MAX_REPEAT = 20
SOURCE_KEY_PATTERN = r"^[a-z0-9][a-z0-9_.-]{0,63}$"
COUNTRY_PATTERN = r"^[A-Z]{2}$"


class StateIn(BaseModel):
    """EP-JOB-03 body: both flags required; not both true."""

    model_config = ConfigDict(extra="forbid", strict=True)

    saved: bool
    dismissed: bool

    @model_validator(mode="after")
    def _exclusive(self) -> StateIn:
        if self.saved and self.dismissed:
            raise ValueError("saved and dismissed are mutually exclusive")
        return self


class ReportIn(BaseModel):
    """EP-JOB-04 body. Reasons follow the SPA (src/api/jobs.ts REPORT_REASONS)."""

    model_config = ConfigDict(extra="forbid")

    reason: ReportReason
    note: SafeMultiline | None = Field(default=None, max_length=1000)
