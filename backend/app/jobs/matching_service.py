"""Matching wiring and the ``match_results`` cache (P1-T20 acceptance 4, 5, 7; ARCHITECTURE 5.4).

- Profile input comes ONLY from ``app.profile.repo.confirmed_facts`` (confirmed facts and
  preferences; ``resume_extracted`` facts never feed matching, FR-PROF-3.2).
- Job input is the stored ``jobs`` row mapped to ``app.matching.NormalizedJob``.
- Cache key ``(user_id, job_id, algo_version)`` holding ``profile_revision`` and
  ``job_raw_hash``: a row whose revision or hash differs is stale, recomputed and overwritten;
  every profile write bumps ``users.profile_revision`` (P1-T12), so an edit never serves a stale
  fit.
- Output is labelled "fit" and never a probability; decimals serialize as strings.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.jobs import repo
from app.jobs.savepoint import savepoint
from app.matching import (
    ALGO_VERSION,
    HIGH_FIT_THRESHOLD,
    Evidence,
    JobLocation,
    NormalizedJob,
    ProfileSnapshot,
    SalaryRange,
    match,
)
from app.platform.tenancy import TenantScope
from app.profile.repo import confirmed_facts


def _one_dp(value: Decimal | None) -> Decimal | None:
    """Fit is rounded to 1 decimal by the engine; numeric(5,2) reads back 2 places."""
    return None if value is None else value.quantize(Decimal("0.1"))


@dataclass(frozen=True, slots=True)
class Match:
    """One user/job match, from the cache or freshly computed."""

    job_id: uuid.UUID
    profile_revision: int
    fit_score: Decimal | None
    components: list[dict[str, Any]]
    eligibility: dict[str, Any]
    computed_at: datetime | None

    @property
    def scored(self) -> list[str]:
        return [str(c["name"]) for c in self.components if c.get("scored")]

    @property
    def unscored(self) -> list[str]:
        return [str(c["name"]) for c in self.components if not c.get("scored")]

    @property
    def high_fit(self) -> bool:
        return self.fit_score is not None and self.fit_score >= HIGH_FIT_THRESHOLD

    @property
    def overall(self) -> str:
        return str(self.eligibility.get("overall", "unknown"))

    def score_text(self) -> str | None:
        return None if self.fit_score is None else str(self.fit_score)

    def summary(self) -> dict[str, Any]:
        """EP-JOB-01 ``fit`` (scored_components is a count, API_SPEC 6.1)."""
        return {
            "score": self.score_text(),
            "algo_version": ALGO_VERSION,
            "scored_components": len(self.scored),
            "unscored": self.unscored,
        }

    def detail(self) -> dict[str, Any]:
        """EP-JOB-02 / EP-MATCH-01 ``fit`` with components (scored_components as names)."""
        return {
            "score": self.score_text(),
            "algo_version": ALGO_VERSION,
            "high_fit": self.high_fit,
            "high_fit_threshold": str(HIGH_FIT_THRESHOLD),
            "scored_components": self.scored,
            "unscored": self.unscored,
            "components": self.components,
        }

    def high_fit_ineligible(self) -> bool:
        return self.high_fit and self.overall == "ineligible"


def job_input(row: Mapping[str, Any]) -> NormalizedJob:
    """The matching-relevant subset of a ``jobs`` row."""
    ev = row.get("arrangement_evidence") or None
    salary = None
    if row.get("salary_currency") and row.get("salary_period"):
        salary = SalaryRange(
            minimum=row.get("salary_min"),
            maximum=row.get("salary_max"),
            currency=str(row["salary_currency"]),
            period=str(row["salary_period"]),
        )
    return NormalizedJob(
        title=str(row["title"]),
        description_text=row.get("description_text"),
        seniority=row.get("seniority"),
        work_arrangement=row["work_arrangement"],
        arrangement_evidence=None
        if not isinstance(ev, dict)
        else Evidence(source=str(ev.get("field", "")), quote=ev.get("span")),
        country_restrictions=tuple(c.strip() for c in row.get("country_restrictions") or ()),
        locations=tuple(
            JobLocation(raw=str(loc.get("raw", "")), country_code=loc.get("country_code"))
            for loc in row.get("locations") or ()
            if isinstance(loc, dict)
        ),
        salary=salary,
        sponsorship_status=row["sponsorship_status"],
        sponsorship_evidence_quote=row.get("sponsorship_evidence_quote"),
        sponsorship_evidence_url=row.get("sponsorship_evidence_url"),
    )


class MatchContext:
    """Per-request: the caller's confirmed profile and revision, loaded once."""

    def __init__(self, session: Session, scope: TenantScope) -> None:
        self.session = session
        self.scope = scope
        self.revision = repo.profile_revision(session, scope)
        self._profile: ProfileSnapshot | None = None

    @property
    def profile(self) -> ProfileSnapshot:
        if self._profile is None:
            self._profile = confirmed_facts(self.session, self.scope)
        return self._profile

    def matches(
        self, rows: Sequence[Mapping[str, Any]], *, store: bool = True
    ) -> dict[uuid.UUID, Match | Exception]:
        """Cached or computed match per job row. A failure is returned per job (the list
        stays 200 with ``partial: true``, API_SPEC 6.1), never raised for the whole page.

        Fresh results are written in ONE batched upsert inside a savepoint (review M3/L3); a
        cache write failure never fails the request (the cache is recomputable). ``store=False``
        (the fit_desc candidate scan) computes without writing."""
        cached = repo.cached_matches(
            self.session, self.scope, [r["id"] for r in rows], ALGO_VERSION
        )
        out: dict[uuid.UUID, Match | Exception] = {}
        fresh: list[dict[str, Any]] = []
        for row in rows:
            hit = cached.get(row["id"])
            if (
                hit is not None
                and hit["profile_revision"] == self.revision
                and bytes(hit["job_raw_hash"]) == bytes(row["raw_hash"])
            ):
                out[row["id"]] = Match(
                    row["id"],
                    self.revision,
                    _one_dp(hit["fit_score"]),
                    list(hit["components"]),
                    dict(hit["eligibility"]),
                    hit["computed_at"],
                )
                continue
            try:
                computed = self._compute(row)
            except Exception as exc:  # per-item partial failure (FR-UX-2)
                out[row["id"]] = exc
                continue
            out[row["id"]] = computed
            fresh.append(
                {
                    "job_id": row["id"],
                    "algo_version": ALGO_VERSION,
                    "profile_revision": self.revision,
                    "job_raw_hash": bytes(row["raw_hash"]),
                    "fit_score": computed.fit_score,
                    "components": computed.components,
                    "eligibility": computed.eligibility,
                }
            )
        if store and fresh:
            try:
                with savepoint(self.session):
                    stamps = repo.store_matches(self.session, self.scope, fresh)
            except SQLAlchemyError:
                stamps = {}
            for job_id, stamp in stamps.items():
                m = out[job_id]
                if isinstance(m, Match):
                    out[job_id] = replace(m, computed_at=stamp)
        return out

    def one(self, row: Mapping[str, Any]) -> Match:
        result = self.matches([row])[row["id"]]
        if isinstance(result, Exception):
            raise result
        return result

    def _compute(self, row: Mapping[str, Any]) -> Match:
        result = match(self.profile, job_input(row)).to_dict()
        fit, eligibility = result["fit"], result["eligibility"]
        score = _one_dp(None if fit["score"] is None else Decimal(fit["score"]))
        return Match(row["id"], self.revision, score, fit["components"], eligibility, None)
