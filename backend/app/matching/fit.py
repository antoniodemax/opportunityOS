"""Fit score, algorithm ``fit-1`` (FR-MATCH-1, FR-MATCH-2).

Fit is a weighted mean of five visible components, each 0-100. It describes how well a posting
lines up with the user's stated profile; it is not a probability of being hired.

Components and weights (sum 100):

- ``skills`` (40). If the job lists structured skills: matched / listed. Otherwise the user's
  skills mentioned as whole terms in the title or description, ``min(mentions, 5) / 5``.
  Not scored when the profile has no confirmed skills.
- ``seniority`` (15). Ladder intern < junior < mid < senior < lead < principal < executive.
  Same rung 100, one rung apart 50, further 0. Not scored if either side is missing or the job
  wording is not recognised.
- ``role`` (20). A role preference appearing as a phrase in the title 100; sharing a word with
  the title 50; else 0. Not scored without preferences.
- ``arrangement`` (15). Job arrangement in the user's accepted arrangements 100;
  ``remote_region_unstated`` against a remote preference 50; else 0. Not scored when the job
  arrangement is ``unknown`` or the user stated none.
- ``salary`` (10). Same currency and period only (no conversion). Job top (max, else min) at or
  above the user's minimum 100, else ``job_top / user_min``. Not scored otherwise.

Arithmetic: exact ``Fraction`` math; each displayed value and the final score are rounded once
to one decimal, half-up. The score is the exact weighted mean over SCORED components only (a
not-scored component counts neither as 0 nor as 100), then rounded. All set-like inputs are
case-folded, de-duplicated and sorted, so input order and hash seed never affect the output.
"""

from __future__ import annotations

import re
from decimal import Decimal
from fractions import Fraction
from math import floor

from app.matching.types import (
    CONFIRMED_SOURCES,
    HIGH_FIT_THRESHOLD,
    Component,
    Evidence,
    FitResult,
    NormalizedJob,
    ProfileSnapshot,
    WorkArrangement,
)

WEIGHTS: dict[str, int] = {
    "skills": 40,
    "seniority": 15,
    "role": 20,
    "arrangement": 15,
    "salary": 10,
}
SKILL_MENTION_SATURATION = 5
MIN_TEXT_SKILL_LENGTH = 3

SENIORITY_LADDER: dict[str, int] = {
    "intern": 0,
    "junior": 1,
    "mid": 2,
    "senior": 3,
    "lead": 4,
    "principal": 5,
    "executive": 6,
}
_SENIORITY_SYNONYMS: dict[str, str] = {
    "internship": "intern",
    "entry": "junior",
    "entry level": "junior",
    "graduate": "junior",
    "jr": "junior",
    "mid level": "mid",
    "middle": "mid",
    "intermediate": "mid",
    "sr": "senior",
    "staff": "lead",
    "director": "executive",
}
_REMOTE_PREFS = frozenset({WorkArrangement.WORLDWIDE_REMOTE, WorkArrangement.COUNTRY_REMOTE})
_ROLE_STOPWORDS = frozenset({"a", "an", "and", "of", "the", "to", "in", "for", "or", "with"})
_HUNDRED = Fraction(100)


def round_half_up_1dp(value: Fraction) -> Decimal:
    """Round a non-negative exact value to one decimal, half-up (pinned by tests)."""
    tenths = floor(value * 10 + Fraction(1, 2))
    return Decimal(tenths).scaleb(-1)


def is_high_fit(score: Decimal | None) -> bool:
    return score is not None and score >= HIGH_FIT_THRESHOLD


def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


def text_matchable(skill: str) -> bool:
    """Free-text matching skips short plain words (Go, R, C) that collide with ordinary
    English; they still count against structured job tags. Symbols (C#, F#) are distinctive."""
    return len(skill) >= MIN_TEXT_SKILL_LENGTH or not skill.isalnum()


def term_pattern(term: str) -> re.Pattern[str]:
    """Whole-term, case-insensitive match that keeps C++, C#, .NET and Node.js intact."""
    return re.compile(r"(?<![\w+#])" + re.escape(term) + r"(?![\w+#])", re.IGNORECASE)


def _not_scored(name: str, note: str) -> Component:
    return Component(name=name, weight=WEIGHTS[name], scored=False, value=None, note=note)


def _scored(
    name: str,
    exact: Fraction,
    *,
    matched: tuple[str, ...] = (),
    missing: tuple[str, ...] = (),
    evidence: tuple[Evidence, ...] = (),
    note: str = "",
) -> tuple[Component, Fraction]:
    comp = Component(
        name=name,
        weight=WEIGHTS[name],
        scored=True,
        value=round_half_up_1dp(exact),
        matched=matched,
        missing=missing,
        evidence=evidence,
        note=note,
    )
    return comp, exact


def _skills(profile: ProfileSnapshot, job: NormalizedJob) -> tuple[Component, Fraction | None]:
    mine = sorted({_norm(s.name) for s in profile.skills if s.source in CONFIRMED_SOURCES} - {""})
    if not mine:
        return _not_scored("skills", "no confirmed skills in profile"), None
    listed = sorted({_norm(s) for s in job.skills} - {""})
    if listed:
        have = set(mine)
        matched = tuple(s for s in listed if s in have)
        missing = tuple(s for s in listed if s not in have)
        ev = tuple(Evidence(source="job.skills", quote=s) for s in matched)
        return _scored(
            "skills",
            Fraction(len(matched), len(listed)) * _HUNDRED,
            matched=matched,
            missing=missing,
            evidence=ev,
            note="share of the job's listed skills found in your confirmed skills",
        )
    searchable = [s for s in mine if text_matchable(s)]
    if not searchable:
        return (
            _not_scored(
                "skills", "job lists no structured skills and your skills are too short to search"
            ),
            None,
        )
    found: list[str] = []
    evidence: list[Evidence] = []
    for skill in searchable:
        for field, text in (("title", job.title), ("description", job.description_text or "")):
            hit = term_pattern(skill).search(text)
            if hit:
                found.append(skill)
                evidence.append(Evidence(source=field, quote=hit.group(0), span=hit.span()))
                break
    exact = Fraction(min(len(found), SKILL_MENTION_SATURATION), SKILL_MENTION_SATURATION) * _HUNDRED
    return _scored(
        "skills",
        exact,
        matched=tuple(found),
        evidence=tuple(evidence),
        note=(
            "job lists no structured skills; scored from your skills mentioned in the posting "
            f"(full marks at {SKILL_MENTION_SATURATION})"
        ),
    )


def seniority_rung(raw: str | None) -> int | None:
    if raw is None:
        return None
    key = " ".join(re.sub(r"[^\w]+", " ", raw.casefold()).split())
    key = _SENIORITY_SYNONYMS.get(key, key)
    return SENIORITY_LADDER.get(key)


def _seniority(profile: ProfileSnapshot, job: NormalizedJob) -> tuple[Component, Fraction | None]:
    mine = seniority_rung(profile.seniority)
    if mine is None:
        return _not_scored("seniority", "profile states no seniority"), None
    theirs = seniority_rung(job.seniority)
    if theirs is None:
        note = "job states no seniority" if not job.seniority else "job seniority not recognised"
        return _not_scored("seniority", note), None
    gap = abs(mine - theirs)
    exact = _HUNDRED if gap == 0 else Fraction(50) if gap == 1 else Fraction(0)
    return _scored(
        "seniority",
        exact,
        evidence=(Evidence(source="seniority", quote=job.seniority),),
        note=f"{gap} level(s) apart",
    )


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[\w+#]+", text.casefold()) if t not in _ROLE_STOPWORDS}


def _role(profile: ProfileSnapshot, job: NormalizedJob) -> tuple[Component, Fraction | None]:
    prefs = sorted({_norm(p) for p in profile.role_preferences} - {""})
    if not prefs:
        return _not_scored("role", "no role preferences in profile"), None
    title_tokens = _tokens(job.title)
    exact_hits = [p for p in prefs if term_pattern(p).search(job.title)]
    partial = [p for p in prefs if _tokens(p) & title_tokens]
    ev = (Evidence(source="title", quote=job.title),)
    if exact_hits:
        return _scored("role", _HUNDRED, matched=tuple(exact_hits), evidence=ev)
    if partial:
        return _scored(
            "role", Fraction(50), matched=tuple(partial), evidence=ev, note="partial title match"
        )
    return _scored("role", Fraction(0), missing=tuple(prefs), evidence=ev)


def _arrangement(profile: ProfileSnapshot, job: NormalizedJob) -> tuple[Component, Fraction | None]:
    prefs = sorted(set(profile.work_arrangements) - {WorkArrangement.UNKNOWN})
    if not prefs:
        return _not_scored("arrangement", "no accepted work arrangements in profile"), None
    arr = job.work_arrangement
    if arr == WorkArrangement.UNKNOWN:
        return _not_scored("arrangement", "job work arrangement unknown"), None
    ev = (job.arrangement_evidence or Evidence(source="work_arrangement", quote=str(arr)),)
    if arr in prefs:
        return _scored("arrangement", _HUNDRED, matched=(str(arr),), evidence=ev)
    if arr == WorkArrangement.REMOTE_REGION_UNSTATED and _REMOTE_PREFS & set(prefs):
        return _scored(
            "arrangement", Fraction(50), evidence=ev, note="remote, but the region is not stated"
        )
    return _scored("arrangement", Fraction(0), missing=tuple(str(p) for p in prefs), evidence=ev)


def _salary(profile: ProfileSnapshot, job: NormalizedJob) -> tuple[Component, Fraction | None]:
    mine = profile.salary
    if mine is None or mine.minimum is None:
        return _not_scored("salary", "profile states no minimum salary"), None
    theirs = job.salary
    if theirs is None:
        return _not_scored("salary", "job states no salary"), None
    top = theirs.maximum if theirs.maximum is not None else theirs.minimum
    if top is None:
        return _not_scored("salary", "job states no salary"), None
    if (theirs.currency.upper(), theirs.period) != (mine.currency.upper(), mine.period):
        return _not_scored("salary", "different currency or period; no conversion is made"), None
    want = Fraction(mine.minimum)
    offered = Fraction(top)
    exact = _HUNDRED if want <= 0 or offered >= want else offered / want * _HUNDRED
    return _scored(
        "salary",
        exact,
        evidence=(Evidence(source="salary", quote=f"{top} {theirs.currency} per {theirs.period}"),),
    )


def compute_fit(profile: ProfileSnapshot, job: NormalizedJob) -> FitResult:
    parts = [
        _skills(profile, job),
        _seniority(profile, job),
        _role(profile, job),
        _arrangement(profile, job),
        _salary(profile, job),
    ]
    scored = [(c, exact) for c, exact in parts if exact is not None]
    if scored:
        total_weight = sum(c.weight for c, _ in scored)
        mean = sum((exact * c.weight for c, exact in scored), Fraction(0)) / total_weight
        score: Decimal | None = round_half_up_1dp(mean)
    else:
        score = None
    return FitResult(
        score=score,
        components=tuple(c for c, _ in parts),
        scored_components=tuple(c.name for c, _ in scored),
        high_fit=is_high_fit(score),
    )
