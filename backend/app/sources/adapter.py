"""Source adapter interface and normalized job contract (INTEGRATIONS D, DATABASE_SCHEMA 5.3).

DB-free: this module defines what an adapter hands to ingestion (P1-T17). Rules enforced by
validation, so a buggy adapter cannot produce a row that breaks them:
- `canonical_url` is required, https, and has no userinfo, port or IP literal; `apply_url` is
  None for every Phase 1 source (D2) and https when present.
- There is NO logo field and no raw-HTML field (D10, Jobicy storage rule); `extra="forbid"`
  rejects any attempt to add one. Raw HTML exists only as `raw_description_sha256`.
- `sponsorship_status` carries evidence only for `available`/`unavailable`; `unstated` (Jobicy,
  no field in the feed) and `unknown` never carry evidence (D3). Both map to eligibility
  `unknown` downstream, never eligible.
- `work_arrangement` uses the DATABASE_SCHEMA 5.3 vocabulary and every classification carries
  `arrangement_evidence` (FR-MATCH-4.2).
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import field
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

from pydantic import ConfigDict, field_validator, model_validator
from pydantic.dataclasses import dataclass

WorkArrangement = Literal[
    "worldwide_remote", "country_remote", "remote_region_unstated", "hybrid", "onsite", "unknown"
]
SponsorshipStatus = Literal["available", "unavailable", "unknown", "unstated"]
JobStatus = Literal["active", "closed", "unknown"]
SalaryPeriod = Literal["year", "month", "week", "day", "hour"]
PassOutcome = Literal["complete", "partial", "deferred", "failed", "rate_limited"]

MAX_TITLE_CHARS = 300
MAX_COMPANY_CHARS = 200
MAX_URL_CHARS = 2048

_STRICT = ConfigDict(extra="forbid")
_LDH = re.compile(
    r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*"
    r"\.[a-z]([a-z0-9-]{0,61}[a-z0-9])?$"
)


# Whitespace, controls, backslash and characters that are never legal unescaped in a URL
# (RFC 3986); a listing URL containing them is malformed or hostile.
_URL_FORBIDDEN = re.compile(r"[\s\x00-\x1f\x7f-\x9f\\<>\"'`{}|^]")


class QuarantineError(ValueError):
    """An item that must not be stored. `reason` is a stable code recorded on the run."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


def safe_https_url(value: str) -> str:
    """Mirror of the `public.safe_https_url` domain (DATABASE_SCHEMA 5.3, M-13).

    https, lower-case ASCII LDH host with >= 2 labels and an alphabetic TLD, no userinfo,
    no IP literal, port 443 or none, no whitespace. Returns the URL with the host lower-cased.
    """
    if not value or len(value) > MAX_URL_CHARS or _URL_FORBIDDEN.search(value):
        raise ValueError("url_invalid")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise ValueError("url_invalid") from exc
    if parts.scheme != "https":
        raise ValueError("url_not_https")
    if "@" in parts.netloc:
        raise ValueError("url_userinfo")
    if port not in (None, 443):
        raise ValueError("url_port")
    host = (parts.hostname or "").rstrip(".")
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        pass
    else:
        raise ValueError("url_ip_literal")
    try:
        host = host.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise ValueError("url_invalid") from exc
    if not _LDH.match(host):
        raise ValueError("url_invalid")
    netloc = host if port is None else f"{host}:{port}"
    rebuilt = f"https://{netloc}{parts.path or '/'}"
    if parts.query:
        rebuilt += f"?{parts.query}"
    return rebuilt


def url_host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


@dataclass(frozen=True, config=_STRICT)
class Evidence:
    """Where a classification came from (FR-MATCH-4.2): source field, verbatim span, rule."""

    field: str
    span: str
    rule: str


@dataclass(frozen=True, config=_STRICT)
class Location:
    raw: str
    country_code: str | None = None

    @field_validator("country_code")
    @classmethod
    def _iso(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"[A-Z]{2}", value):
            raise ValueError("country_code must be ISO 3166-1 alpha-2")
        return value


@dataclass(frozen=True, config=_STRICT)
class NormalizedJob:
    # Identity
    source: str
    source_job_id: str
    canonical_url: str
    title: str
    company: str
    # Location / remote
    work_arrangement: WorkArrangement
    arrangement_evidence: Evidence
    # Content (sanitized only; raw HTML exists only as its hash)
    description_sanitized: list[dict[str, Any]]
    description_text: str
    raw_description_sha256: bytes | None
    # Provenance
    fetched_at: datetime
    adapter_version: str
    license_note: str
    attribution_text: str
    raw_payload_hash: bytes
    raw_hash: bytes
    dedup_key: str
    # Optional / nullable
    apply_url: str | None = None
    excerpt: str | None = None
    locations: list[Location] = field(default_factory=list)
    country_restrictions: list[str] | None = None
    employment_type: str | None = None
    seniority: str | None = None
    categories: list[str] = field(default_factory=list)
    salary_min: Decimal | None = None
    salary_max: Decimal | None = None
    salary_currency: str | None = None
    salary_period: SalaryPeriod | None = None
    sponsorship_status: SponsorshipStatus = "unstated"
    sponsorship_evidence_quote: str | None = None
    sponsorship_evidence_url: str | None = None
    posted_at: datetime | None = None
    expires_at: datetime | None = None
    status: JobStatus = "active"

    @field_validator("canonical_url")
    @classmethod
    def _canonical(cls, value: str) -> str:
        return safe_https_url(value)

    @field_validator("apply_url", "sponsorship_evidence_url")
    @classmethod
    def _optional_url(cls, value: str | None) -> str | None:
        return None if value is None else safe_https_url(value)

    @field_validator("title", "company", "source_job_id", "source", "attribution_text")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("salary_currency")
    @classmethod
    def _currency(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"[A-Z]{3}", value):
            raise ValueError("salary_currency must be ISO 4217")
        return value

    @field_validator("country_restrictions")
    @classmethod
    def _countries(cls, value: list[str] | None) -> list[str] | None:
        if value is not None and not all(re.fullmatch(r"[A-Z]{2}", c) for c in value):
            raise ValueError("country_restrictions must be ISO alpha-2 codes")
        return value

    @field_validator("fetched_at", "posted_at", "expires_at")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.utcoffset() is None:
            raise ValueError("timestamps must be timezone-aware")
        return value

    @model_validator(mode="after")
    def _rules(self) -> NormalizedJob:
        if len(self.title) > MAX_TITLE_CHARS or len(self.company) > MAX_COMPANY_CHARS:
            raise ValueError("title/company over length cap")
        evidence = (self.sponsorship_evidence_quote, self.sponsorship_evidence_url)
        if self.sponsorship_status in ("available", "unavailable"):
            if None in evidence:
                raise ValueError("sponsorship available/unavailable requires evidence")
        elif evidence != (None, None):
            raise ValueError("sponsorship unstated/unknown must not carry evidence")
        if (self.work_arrangement == "country_remote") != bool(self.country_restrictions):
            raise ValueError("country_restrictions iff work_arrangement == country_remote")
        if (
            self.salary_min is not None
            and self.salary_max is not None
            and self.salary_min > self.salary_max
        ):
            raise ValueError("salary_min > salary_max")
        if len(self.raw_payload_hash) != 32 or len(self.raw_hash) != 32:
            raise ValueError("hashes must be SHA-256 digests")
        if self.raw_description_sha256 is not None and len(self.raw_description_sha256) != 32:
            raise ValueError("raw_description_sha256 must be a SHA-256 digest")
        return self


# --- helpers shared by adapters -----------------------------------------------------------


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def dedup_key(company: str, title: str, work_arrangement: str, countries: Sequence[str]) -> str:
    """Cross-source key (INTEGRATIONS D): normalized company|title|location, SHA-256 hex."""
    location = work_arrangement + ":" + ",".join(sorted(countries))
    material = "|".join((_fold(company), _fold(title), location))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


# --- adapter interface --------------------------------------------------------------------


@dataclass(frozen=True, config=_STRICT)
class PassResult:
    """One bounded fetch pass.

    WARNING: `items` are the raw provider dicts, still untrusted and still holding raw
    description HTML (and fields such as logo URLs). T17 must pass each item through the
    adapter's `normalize()` and must NEVER persist, log or cache `items` themselves
    (Jobicy storage rule: only the sanitized text and a SHA-256 of the raw HTML are kept).
    """

    outcome: PassOutcome
    items: list[Any] = field(default_factory=list)  # untrusted: may hold non-objects
    pages: int = 0
    http_statuses: list[int] = field(default_factory=list)
    restarted: bool = False
    retry_after_s: float | None = None  # set when outcome is deferred / rate_limited
    error: str | None = None


@dataclass(frozen=True, config=_STRICT)
class SourceHealth:
    status: Literal["ok", "degraded", "down", "unknown"]
    detail: str = ""


class HttpGetter(Protocol):
    """The only outbound capability an adapter receives (implemented by SafeHttpClient)."""

    def get(self, url: str, params: Mapping[str, str] | None = None) -> Any: ...


class SourceAdapter(Protocol):
    key: str
    adapter_version: str

    def fetch(
        self, http: HttpGetter, *, now: datetime, last_pass_at: datetime | None
    ) -> PassResult:
        """One bounded, rate-limited pass. Never raises for provider errors; reports them."""
        ...

    def normalize(self, item: Mapping[str, Any], *, fetched_at: datetime) -> NormalizedJob:
        """Validate and map one raw item. Raises QuarantineError with a reason code."""
        ...

    def health(self, last: PassResult | None) -> SourceHealth: ...
