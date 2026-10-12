"""Build matching inputs from plain JSON-style mappings (golden vectors, Hypothesis)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.matching import (
    Evidence,
    FactSource,
    JobLocation,
    NormalizedJob,
    ProfileSnapshot,
    SalaryRange,
    Skill,
    SponsorshipStatus,
    WorkArrangement,
)


def _dec(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _salary(raw: dict[str, Any] | None) -> SalaryRange | None:
    if raw is None:
        return None
    return SalaryRange(
        minimum=_dec(raw.get("min")),
        maximum=_dec(raw.get("max")),
        currency=raw["currency"],
        period=raw["period"],
    )


def profile_from(raw: dict[str, Any]) -> ProfileSnapshot:
    skills = tuple(
        Skill(name=s, source=FactSource.USER_ENTERED)
        if isinstance(s, str)
        else Skill(name=s["name"], source=FactSource(s["source"]))
        for s in raw.get("skills", [])
    )
    return ProfileSnapshot(
        skills=skills,
        seniority=raw.get("seniority"),
        role_preferences=tuple(raw.get("role_preferences", [])),
        work_arrangements=tuple(WorkArrangement(a) for a in raw.get("work_arrangements", [])),
        salary=_salary(raw.get("salary")),
        target_countries=tuple(raw.get("target_countries", [])),
        current_country=raw.get("current_country"),
        relocation=raw.get("relocation"),
        sponsorship_needed=raw.get("sponsorship_needed"),
        languages=tuple(raw.get("languages", [])),
    )


def job_from(raw: dict[str, Any]) -> NormalizedJob:
    ev = raw.get("arrangement_evidence")
    return NormalizedJob(
        title=raw["title"],
        description_text=raw.get("description_text"),
        skills=tuple(raw.get("skills", [])),
        seniority=raw.get("seniority"),
        work_arrangement=WorkArrangement(raw.get("work_arrangement", "unknown")),
        arrangement_evidence=None
        if ev is None
        else Evidence(source=ev["source"], quote=ev["quote"]),
        country_restrictions=tuple(raw.get("country_restrictions", [])),
        locations=tuple(
            JobLocation(raw=loc["raw"], country_code=loc.get("country_code"))
            for loc in raw.get("locations", [])
        ),
        salary=_salary(raw.get("salary")),
        sponsorship_status=SponsorshipStatus(raw.get("sponsorship_status", "unstated")),
        sponsorship_evidence_quote=raw.get("sponsorship_evidence_quote"),
        sponsorship_evidence_url=raw.get("sponsorship_evidence_url"),
        required_languages=tuple(raw.get("required_languages", [])),
    )
