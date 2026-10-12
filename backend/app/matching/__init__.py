"""Deterministic matching: fit score, eligibility and work-arrangement taxonomy.

Pure module (ARCHITECTURE 4 rule 2): imports nothing else from the project and does no I/O,
database, network or clock access. Fit is a weighted fit score, never a hiring probability.
"""

from app.matching.eligibility import evaluate_eligibility, overall_status
from app.matching.engine import MatchResult, match
from app.matching.fit import WEIGHTS, compute_fit, is_high_fit, round_half_up_1dp
from app.matching.taxonomy import classify_work_arrangement
from app.matching.types import (
    ALGO_VERSION,
    CONFIRMED_SOURCES,
    HIGH_FIT_THRESHOLD,
    ArrangementClassification,
    Component,
    Constraint,
    ConstraintStatus,
    Eligibility,
    Evidence,
    FactSource,
    FitResult,
    JobLocation,
    NormalizedJob,
    ProfileSnapshot,
    SalaryRange,
    Skill,
    SponsorshipStatus,
    WorkArrangement,
)

__all__ = [
    "ALGO_VERSION",
    "CONFIRMED_SOURCES",
    "HIGH_FIT_THRESHOLD",
    "WEIGHTS",
    "ArrangementClassification",
    "Component",
    "Constraint",
    "ConstraintStatus",
    "Eligibility",
    "Evidence",
    "FactSource",
    "FitResult",
    "JobLocation",
    "MatchResult",
    "NormalizedJob",
    "ProfileSnapshot",
    "SalaryRange",
    "Skill",
    "SponsorshipStatus",
    "WorkArrangement",
    "classify_work_arrangement",
    "compute_fit",
    "evaluate_eligibility",
    "is_high_fit",
    "match",
    "overall_status",
    "round_half_up_1dp",
]
