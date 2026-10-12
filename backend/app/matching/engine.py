"""Combine fit and eligibility into one result with a canonical serialization (FR-MATCH-1..3)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from app.matching.eligibility import evaluate_eligibility
from app.matching.fit import compute_fit
from app.matching.types import (
    ALGO_VERSION,
    HIGH_FIT_THRESHOLD,
    Component,
    Constraint,
    ConstraintStatus,
    Eligibility,
    Evidence,
    FitResult,
    NormalizedJob,
    ProfileSnapshot,
)


def _evidence(ev: Evidence) -> dict[str, Any]:
    return {
        "source": ev.source,
        "quote": ev.quote,
        "span": None if ev.span is None else [ev.span[0], ev.span[1]],
        "url": ev.url,
    }


def _component(c: Component) -> dict[str, Any]:
    return {
        "name": c.name,
        "weight": c.weight,
        "scored": c.scored,
        "value": None if c.value is None else str(c.value),
        "matched": list(c.matched),
        "missing": list(c.missing),
        "evidence": [_evidence(e) for e in c.evidence],
        "note": c.note,
    }


def _constraint(c: Constraint) -> dict[str, Any]:
    return {
        "name": c.name,
        "status": c.status.value,
        "evidence": [_evidence(e) for e in c.evidence],
        "note": c.note,
    }


@dataclass(frozen=True, slots=True)
class MatchResult:
    algo_version: str
    fit: FitResult
    eligibility: Eligibility
    high_fit_ineligible: bool

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe form; decimals are strings so no float formatting is involved."""
        return {
            "algo_version": self.algo_version,
            "fit": {
                "score": None if self.fit.score is None else str(self.fit.score),
                "high_fit": self.fit.high_fit,
                "high_fit_threshold": str(HIGH_FIT_THRESHOLD),
                "scored_components": list(self.fit.scored_components),
                "components": [_component(c) for c in self.fit.components],
            },
            "eligibility": {
                "overall": self.eligibility.overall.value,
                "constraints": [_constraint(c) for c in self.eligibility.constraints],
            },
            "high_fit_ineligible": self.high_fit_ineligible,
        }

    def canonical_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def match(profile: ProfileSnapshot, job: NormalizedJob) -> MatchResult:
    """Pure: same inputs and ``ALGO_VERSION`` always give the same result."""
    fit = compute_fit(profile, job)
    eligibility = evaluate_eligibility(profile, job)
    return MatchResult(
        algo_version=ALGO_VERSION,
        fit=fit,
        eligibility=eligibility,
        high_fit_ineligible=fit.high_fit and eligibility.overall == ConstraintStatus.INELIGIBLE,
    )
