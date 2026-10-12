"""Typed inputs and outputs for deterministic matching (ARCHITECTURE 4, 5.4).

Pure data: no project imports, no DB, no network, no clock. Inputs mirror DATABASE_SCHEMA 4
(``profiles``, ``profile_skills``) and 5.3 (``jobs``); outputs mirror 5.7 (``match_results``)
and the API_SPEC 6.2 ``fit`` / ``eligibility`` objects.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

ALGO_VERSION = "fit-1"
"""Stored with every result (FR-MATCH-1.3). Any change to an expected golden value bumps this."""

HIGH_FIT_THRESHOLD = Decimal(70)
"""FR-MATCH-3.1: "high fit" means fit >= 70/100. A fit, not a hiring probability."""


class WorkArrangement(StrEnum):
    """FR-MATCH-4 taxonomy; same values as the ``jobs.work_arrangement`` CHECK."""

    WORLDWIDE_REMOTE = "worldwide_remote"
    COUNTRY_REMOTE = "country_remote"
    REMOTE_REGION_UNSTATED = "remote_region_unstated"
    HYBRID = "hybrid"
    ONSITE = "onsite"
    UNKNOWN = "unknown"


class SponsorshipStatus(StrEnum):
    """``jobs.sponsorship_status`` (FR-MATCH-5); ``unstated``/``unknown`` never mean eligible."""

    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"
    UNSTATED = "unstated"


class ConstraintStatus(StrEnum):
    """Per-constraint status. ``not_applicable`` is only ever a constraint status (the user's
    stated facts make the constraint irrelevant); ``overall`` is one of the other three."""

    ELIGIBLE = "eligible"
    INELIGIBLE = "ineligible"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


class FactSource(StrEnum):
    """Profile fact provenance (FR-PROF-3.1). Only confirmed sources feed matching."""

    USER_ENTERED = "user_entered"
    RESUME_EXTRACTED = "resume_extracted"
    CONFIRMED_FROM_EXTRACTION = "confirmed_from_extraction"


CONFIRMED_SOURCES = frozenset({FactSource.USER_ENTERED, FactSource.CONFIRMED_FROM_EXTRACTION})


def coerce_arrangement(value: object) -> WorkArrangement:
    """Fail closed: any value outside the taxonomy becomes ``unknown``."""
    if not isinstance(value, str):
        return WorkArrangement.UNKNOWN
    try:
        return WorkArrangement(value)
    except ValueError:
        return WorkArrangement.UNKNOWN


def coerce_sponsorship(value: object) -> SponsorshipStatus:
    """Fail closed: any unrecognised status becomes ``unknown`` (never ``unavailable``)."""
    if not isinstance(value, str):
        return SponsorshipStatus.UNKNOWN
    try:
        return SponsorshipStatus(value)
    except ValueError:
        return SponsorshipStatus.UNKNOWN


def alpha2(value: str | None) -> str | None:
    """Upper-cased ISO 3166-1 alpha-2 shape (two ASCII letters), else None."""
    if value is None:
        return None
    code = value.strip().upper()
    return code if len(code) == 2 and code.isascii() and code.isalpha() else None


@dataclass(frozen=True, slots=True)
class Evidence:
    """Where a value came from: a field name, optionally a verbatim quote and its span."""

    source: str
    quote: str | None = None
    span: tuple[int, int] | None = None
    url: str | None = None


@dataclass(frozen=True, slots=True)
class Skill:
    name: str
    source: FactSource = FactSource.USER_ENTERED


@dataclass(frozen=True, slots=True)
class SalaryRange:
    """Both bounds optional; currency and period are required (no silent conversion)."""

    minimum: Decimal | None
    maximum: Decimal | None
    currency: str
    period: str


@dataclass(frozen=True, slots=True)
class ProfileSnapshot:
    """Confirmed profile facts at one ``profile_revision``. Every field is optional."""

    skills: tuple[Skill, ...] = ()
    seniority: str | None = None
    role_preferences: tuple[str, ...] = ()
    work_arrangements: tuple[WorkArrangement, ...] = ()
    salary: SalaryRange | None = None
    target_countries: tuple[str, ...] = ()
    current_country: str | None = None
    relocation: str | None = None  # 'yes' | 'no' | 'conditional'
    sponsorship_needed: str | None = None  # 'yes' | 'no' | 'unsure'
    languages: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        coerced = tuple(coerce_arrangement(a) for a in self.work_arrangements)
        object.__setattr__(self, "work_arrangements", coerced)


@dataclass(frozen=True, slots=True)
class JobLocation:
    raw: str
    country_code: str | None = None
    city: str | None = None


@dataclass(frozen=True, slots=True)
class NormalizedJob:
    """The matching-relevant subset of a ``jobs`` row (DATABASE_SCHEMA 5.3)."""

    title: str
    description_text: str | None = None
    skills: tuple[str, ...] = ()  # structured tags from the source, if any
    seniority: str | None = None
    work_arrangement: WorkArrangement = WorkArrangement.UNKNOWN
    arrangement_evidence: Evidence | None = None
    country_restrictions: tuple[str, ...] = ()
    locations: tuple[JobLocation, ...] = ()
    salary: SalaryRange | None = None
    sponsorship_status: SponsorshipStatus = SponsorshipStatus.UNSTATED
    sponsorship_evidence_quote: str | None = None
    sponsorship_evidence_url: str | None = None
    required_languages: tuple[str, ...] = ()  # only when the posting states them

    def __post_init__(self) -> None:
        object.__setattr__(self, "work_arrangement", coerce_arrangement(self.work_arrangement))
        object.__setattr__(self, "sponsorship_status", coerce_sponsorship(self.sponsorship_status))


@dataclass(frozen=True, slots=True)
class Component:
    """One visible fit component (FR-MATCH-2): value 0-100 or None when not scored."""

    name: str
    weight: int
    scored: bool
    value: Decimal | None
    matched: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    evidence: tuple[Evidence, ...] = ()
    note: str = ""


@dataclass(frozen=True, slots=True)
class FitResult:
    score: Decimal | None
    components: tuple[Component, ...]
    scored_components: tuple[str, ...]
    high_fit: bool


@dataclass(frozen=True, slots=True)
class Constraint:
    name: str
    status: ConstraintStatus
    evidence: tuple[Evidence, ...] = ()
    note: str = ""


@dataclass(frozen=True, slots=True)
class Eligibility:
    constraints: tuple[Constraint, ...]
    overall: ConstraintStatus


@dataclass(frozen=True, slots=True)
class ArrangementClassification:
    arrangement: WorkArrangement
    country_restrictions: tuple[str, ...]
    evidence: Evidence | None
