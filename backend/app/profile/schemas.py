"""Request/response models for the profile routes (API_SPEC 5, EP-PROF-01..06; DATABASE_SCHEMA 4).

Every request model is ``extra="forbid"``, so a client cannot send ``source``, ``id`` or
``user_id``: the service forces ``source='user_entered'`` (FR-PROF-3). Field names and limits
are the DATABASE_SCHEMA 4 columns and their CHECKs; the SPA (src/api/profile.ts) decodes the
same names. Optional strings that are blank become null. URL fields are http/https only
(API_SPEC 1.4); a URL with an upper-case scheme is rejected rather than rewritten.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Final, Literal
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from app.platform.safetext import check_multiline, check_single

COLLECTIONS: Final = ("skills", "experiences", "educations", "projects", "credentials", "links")
TABLES: Final = {c: f"profile_{c}" for c in COLLECTIONS}

_IN = ConfigDict(extra="forbid")


def _blank_to_none(value: Any) -> Any:
    if isinstance(value, str) and not value.strip():
        return None
    return value.strip() if isinstance(value, str) else value


def _strip(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


def _check_url(value: str | None) -> str | None:
    if value is None:
        return None
    if not (value.startswith("https://") or value.startswith("http://")):
        raise ValueError("url must use http or https")
    if any(ch.isspace() or ord(ch) < 32 for ch in value):
        raise ValueError("url must not contain whitespace or control characters")
    if not urlsplit(value).netloc:
        raise ValueError("url must name a host")
    return value


# Review M2: every free-text field refuses NUL, C0/C1 controls and bidi overrides (422);
# only the multi-line description allows newline and tab.
_Single = AfterValidator(check_single)
Name100 = Annotated[str, BeforeValidator(_strip), Field(min_length=1, max_length=100), _Single]
Name200 = Annotated[str, BeforeValidator(_strip), Field(min_length=1, max_length=200), _Single]
Opt50 = Annotated[
    Annotated[str, Field(max_length=50), _Single] | None, BeforeValidator(_blank_to_none)
]
Opt200 = Annotated[
    Annotated[str, Field(max_length=200), _Single] | None, BeforeValidator(_blank_to_none)
]
Opt300 = Annotated[
    Annotated[str, Field(max_length=300), _Single] | None, BeforeValidator(_blank_to_none)
]
Opt4000 = Annotated[
    Annotated[str, Field(max_length=4000), AfterValidator(check_multiline)] | None,
    BeforeValidator(_blank_to_none),
]
_Url = Annotated[str, Field(max_length=2048), _Single, AfterValidator(_check_url)]
OptUrl = Annotated[_Url | None, BeforeValidator(_blank_to_none)]
ReqUrl = Annotated[
    str, BeforeValidator(_strip), Field(max_length=2048), _Single, AfterValidator(_check_url)
]
Years = Annotated[Decimal, Field(ge=0, le=80, max_digits=4, decimal_places=1)]
ListItem = Annotated[str, BeforeValidator(_strip), Field(min_length=1, max_length=100), _Single]


def _dedupe(values: list[str] | None) -> list[str] | None:
    if values is None:
        return None
    return list(dict.fromkeys(values))


def _ordered(start: date | None, end: date | None) -> None:
    if start is not None and end is not None and end < start:
        raise ValueError("end date must not be before start date")


# --- Fact collections (EP-PROF-03..06) -----------------------------------------------------------


class SkillIn(BaseModel):
    model_config = _IN
    name: Name100
    level: Opt50 = None
    years: Years | None = None


class ExperienceIn(BaseModel):
    model_config = _IN
    title: Name200
    company: Name200
    start_date: date
    end_date: date | None = None
    description: Opt4000 = None

    @model_validator(mode="after")
    def _dates(self) -> ExperienceIn:
        _ordered(self.start_date, self.end_date)
        return self


class EducationIn(BaseModel):
    model_config = _IN
    institution: Name200
    credential: Opt200 = None
    field: Opt200 = None
    start_date: date | None = None
    end_date: date | None = None

    @model_validator(mode="after")
    def _dates(self) -> EducationIn:
        _ordered(self.start_date, self.end_date)
        return self


class ProjectIn(BaseModel):
    model_config = _IN
    name: Name200
    description: Opt4000 = None
    url: OptUrl = None
    skills: Annotated[list[ListItem], AfterValidator(_dedupe), Field(max_length=50)] = []


class CredentialIn(BaseModel):
    model_config = _IN
    name: Name200
    issuer: Opt200 = None
    issued_on: date | None = None
    expires_on: date | None = None
    url: OptUrl = None

    @model_validator(mode="after")
    def _dates(self) -> CredentialIn:
        _ordered(self.issued_on, self.expires_on)
        return self


class LinkIn(BaseModel):
    model_config = _IN
    label: Name100
    url: ReqUrl


# PATCH bodies: every field optional; only the keys sent are applied (null clears an optional
# field, null on a required field is refused). The merged row is re-validated with the In model.


class SkillPatch(BaseModel):
    model_config = _IN
    name: Name100 | None = None
    level: Opt50 = None
    years: Years | None = None


class ExperiencePatch(BaseModel):
    model_config = _IN
    title: Name200 | None = None
    company: Name200 | None = None
    start_date: date | None = None
    end_date: date | None = None
    description: Opt4000 = None


class EducationPatch(BaseModel):
    model_config = _IN
    institution: Name200 | None = None
    credential: Opt200 = None
    field: Opt200 = None
    start_date: date | None = None
    end_date: date | None = None


class ProjectPatch(BaseModel):
    model_config = _IN
    name: Name200 | None = None
    description: Opt4000 = None
    url: OptUrl = None
    skills: Annotated[list[ListItem], Field(max_length=50)] | None = None


class CredentialPatch(BaseModel):
    model_config = _IN
    name: Name200 | None = None
    issuer: Opt200 = None
    issued_on: date | None = None
    expires_on: date | None = None
    url: OptUrl = None


class LinkPatch(BaseModel):
    model_config = _IN
    label: Name100 | None = None
    url: OptUrl = None


class _FactOut(BaseModel):
    id: uuid.UUID
    source: str
    created_at: datetime
    updated_at: datetime


class ExperienceOut(_FactOut):
    title: str
    company: str
    start_date: date
    end_date: date | None
    description: str | None


class EducationOut(_FactOut):
    institution: str
    credential: str | None
    field: str | None
    start_date: date | None
    end_date: date | None


class ProjectOut(_FactOut):
    name: str
    description: str | None
    url: str | None
    skills: list[str]


class CredentialOut(_FactOut):
    name: str
    issuer: str | None
    issued_on: date | None
    expires_on: date | None
    url: str | None


class LinkOut(_FactOut):
    label: str
    url: str


class SkillOut(_FactOut):
    name: str
    level: str | None
    years: Decimal | None


IN_MODELS: Final[dict[str, type[BaseModel]]] = {
    "skills": SkillIn,
    "experiences": ExperienceIn,
    "educations": EducationIn,
    "projects": ProjectIn,
    "credentials": CredentialIn,
    "links": LinkIn,
}
PATCH_MODELS: Final[dict[str, type[BaseModel]]] = {
    "skills": SkillPatch,
    "experiences": ExperiencePatch,
    "educations": EducationPatch,
    "projects": ProjectPatch,
    "credentials": CredentialPatch,
    "links": LinkPatch,
}
OUT_MODELS: Final[dict[str, type[_FactOut]]] = {
    "skills": SkillOut,
    "experiences": ExperienceOut,
    "educations": EducationOut,
    "projects": ProjectOut,
    "credentials": CredentialOut,
    "links": LinkOut,
}
# Field names a fact table stores beyond the common columns (also the In model's fields).
FACT_FIELDS: Final = {c: tuple(IN_MODELS[c].model_fields) for c in COLLECTIONS}
REQUIRED_FIELDS: Final = {
    c: frozenset(n for n, f in IN_MODELS[c].model_fields.items() if f.is_required())
    for c in COLLECTIONS
}

# --- Preferences (EP-PROF-01/02) ---------------------------------------------------------------

Seniority = Literal["intern", "junior", "mid", "senior", "lead", "principal", "executive"]
Arrangement = Literal["worldwide_remote", "country_remote", "hybrid", "onsite"]
SalaryPeriod = Literal["hour", "day", "month", "year"]
Relocation = Literal["yes", "no", "conditional"]
Sponsorship = Literal["yes", "no", "unsure"]
Country = Annotated[str, Field(pattern=r"^[A-Z]{2}$")]
Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
Role = Annotated[str, BeforeValidator(_strip), Field(min_length=1, max_length=200), _Single]
Language = Annotated[str, BeforeValidator(_strip), Field(min_length=1, max_length=60), _Single]


class PreferencesPatch(BaseModel):
    """EP-PROF-02 body. Absent keys are kept; null clears (lists become empty)."""

    model_config = _IN
    display_name: Opt200 = None
    headline: Opt300 = None
    seniority: Seniority | None = None
    role_preferences: Annotated[list[Role], Field(max_length=50)] | None = None
    work_arrangements: Annotated[list[Arrangement], Field(max_length=4)] | None = None
    salary_currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None
    salary_min: Money | None = None
    salary_max: Money | None = None
    salary_period: SalaryPeriod | None = None
    target_countries: Annotated[list[Country], Field(max_length=250)] | None = None
    relocation: Relocation | None = None
    sponsorship_needed: Sponsorship | None = None
    languages: Annotated[list[Language], Field(max_length=50)] | None = None
    current_country: Country | None = None


class PreferencesOut(BaseModel):
    """The stored preferences (defaults for a user who has not saved any)."""

    display_name: str | None = None
    headline: str | None = None
    seniority: str | None = None
    role_preferences: list[str] = []
    work_arrangements: list[str] = []
    salary_currency: str | None = None
    salary_min: Decimal | None = None
    salary_max: Decimal | None = None
    salary_period: str | None = None
    target_countries: list[str] = []
    relocation: str | None = None
    sponsorship_needed: str | None = None
    languages: list[str] = []
    current_country: str | None = None


PREFERENCE_FIELDS: Final = tuple(PreferencesOut.model_fields)


class MissingOut(BaseModel):
    field: str
    impact: str


class CompletenessOut(BaseModel):
    missing: list[MissingOut]


class ProfileOut(BaseModel):
    preferences: PreferencesOut
    counts: dict[str, int]
    completeness: CompletenessOut
    profile_revision: int
