"""Fit score components (FR-MATCH-1, FR-MATCH-2, FR-MATCH-3 high-fit threshold).

Expected numbers here are computed by hand from the documented fit-1 rules in
``app/matching/fit.py``; they are not copied from the implementation's output.
"""

from __future__ import annotations

import json
import random
from decimal import Decimal
from fractions import Fraction

import pytest
from app.matching import (
    ALGO_VERSION,
    HIGH_FIT_THRESHOLD,
    WEIGHTS,
    Component,
    FactSource,
    FitResult,
    NormalizedJob,
    ProfileSnapshot,
    SalaryRange,
    Skill,
    WorkArrangement,
    compute_fit,
    is_high_fit,
    match,
    round_half_up_1dp,
)

USD_YEAR_100K = SalaryRange(Decimal(100000), Decimal(130000), "USD", "year")


def _profile(**kw: object) -> ProfileSnapshot:
    base: dict[str, object] = {
        "skills": (Skill("Python"), Skill("SQL"), Skill("Docker")),
        "seniority": "senior",
        "role_preferences": ("backend engineer",),
        "work_arrangements": (WorkArrangement.WORLDWIDE_REMOTE,),
        "salary": USD_YEAR_100K,
    }
    base.update(kw)
    return ProfileSnapshot(**base)  # type: ignore[arg-type]


def _job(**kw: object) -> NormalizedJob:
    base: dict[str, object] = {
        "title": "Senior Backend Engineer",
        "skills": ("python", "sql", "kubernetes", "aws"),
        "seniority": "Senior",
        "work_arrangement": WorkArrangement.WORLDWIDE_REMOTE,
        "salary": SalaryRange(Decimal(80000), Decimal(90000), "USD", "year"),
    }
    base.update(kw)
    return NormalizedJob(**base)  # type: ignore[arg-type]


def _comp(fit: FitResult, name: str) -> Component:
    (c,) = [c for c in fit.components if c.name == name]
    return c


def test_algo_version_and_weights_documented() -> None:
    assert ALGO_VERSION == "fit-1"
    assert sum(WEIGHTS.values()) == 100
    assert list(WEIGHTS) == ["skills", "seniority", "role", "arrangement", "salary"]
    assert Decimal(70) == HIGH_FIT_THRESHOLD


def test_hand_computed_full_score() -> None:
    fit = compute_fit(_profile(), _job())
    # skills 2/4=50, seniority 100, role 100, arrangement 100, salary 90000/100000=90
    # (50*40 + 100*15 + 100*20 + 100*15 + 90*10) / 100 = 79.0
    assert fit.score == Decimal("79.0")
    assert fit.high_fit is True
    assert fit.scored_components == ("skills", "seniority", "role", "arrangement", "salary")
    skills = _comp(fit, "skills")
    assert skills.value == Decimal("50.0")
    assert skills.matched == ("python", "sql")
    assert skills.missing == ("aws", "kubernetes")
    assert _comp(fit, "salary").value == Decimal("90.0")


def test_missing_profile_data_is_not_scored_and_excluded() -> None:
    fit = compute_fit(_profile(salary=None), _job())
    salary = _comp(fit, "salary")
    assert salary.scored is False
    assert salary.value is None
    assert "salary" not in fit.scored_components
    # 7000 / 90 = 77.77.. -> 77.8 (excluded, not counted as 0 or 100)
    assert fit.score == Decimal("77.8")


def test_nothing_scored_gives_no_score() -> None:
    fit = compute_fit(ProfileSnapshot(), _job())
    assert fit.score is None
    assert fit.scored_components == ()
    assert fit.high_fit is False
    assert all(not c.scored and c.value is None for c in fit.components)


def test_unconfirmed_resume_facts_never_feed_matching() -> None:
    profile = ProfileSnapshot(skills=(Skill("Kubernetes", FactSource.RESUME_EXTRACTED),))
    fit = compute_fit(profile, _job())
    assert _comp(fit, "skills").scored is False
    confirmed = ProfileSnapshot(skills=(Skill("Kubernetes", FactSource.CONFIRMED_FROM_EXTRACTION),))
    assert _comp(compute_fit(confirmed, _job()), "skills").value == Decimal("25.0")


def test_rounding_is_half_up_on_halfway_cases() -> None:
    assert round_half_up_1dp(Fraction(1, 4)) == Decimal("0.3")  # half-even would give 0.2
    assert round_half_up_1dp(Fraction(5, 8)) == Decimal("0.6")
    assert round_half_up_1dp(Fraction(625, 100)) == Decimal("6.3")
    assert round_half_up_1dp(Fraction(0)) == Decimal("0.0")
    assert round_half_up_1dp(Fraction(100)) == Decimal("100.0")
    # End to end: 1 of 16 job skills matched = 6.25 -> 6.3
    job = _job(skills=(*tuple(f"s{i:02d}" for i in range(15)), "python"))
    fit = compute_fit(ProfileSnapshot(skills=(Skill("Python"),)), job)
    assert fit.score == Decimal("6.3")


def test_high_fit_threshold_boundary() -> None:
    assert is_high_fit(Decimal("70.0")) is True
    assert is_high_fit(Decimal("69.9")) is False
    assert is_high_fit(None) is False
    job = _job(skills=tuple(f"s{i}" for i in range(3)) + tuple(f"m{i}" for i in range(7)))
    profile = ProfileSnapshot(skills=tuple(Skill(f"m{i}") for i in range(7)))
    fit = compute_fit(profile, job)
    assert fit.score == Decimal("70.0")
    assert fit.high_fit is True


def test_skills_from_posting_text_when_job_has_no_skill_list() -> None:
    job = _job(
        skills=(),
        description_text="We use Python and PostgreSQL daily. C++ is a plus. Google Java-based.",
    )
    profile = ProfileSnapshot(skills=(Skill("python"), Skill("C++"), Skill("Rust"), Skill("Go")))
    skills = _comp(compute_fit(profile, job), "skills")
    # 2 mentioned (python, c++), saturates at 5 -> 40.0; "Go" must not match "Google"
    assert skills.value == Decimal("40.0")
    assert skills.matched == ("c++", "python")
    quotes = {(e.quote, e.span) for e in skills.evidence}
    text = job.description_text or ""
    for quote, span in quotes:
        assert span is not None
        assert text[span[0] : span[1]] == quote


def test_whole_term_matching() -> None:
    job = _job(skills=(), description_text="JavaScript and Golang shop")
    profile = ProfileSnapshot(skills=(Skill("Java"), Skill("Go")))
    assert _comp(compute_fit(profile, job), "skills").value == Decimal("0.0")


@pytest.mark.parametrize(
    ("profile_level", "job_level", "expected"),
    [
        ("senior", "Senior", Decimal("100.0")),
        ("senior", "mid-level", Decimal("50.0")),
        ("senior", "Junior", Decimal("0.0")),
        ("senior", "Sr.", Decimal("100.0")),
        ("junior", "entry level", Decimal("100.0")),
    ],
)
def test_seniority(profile_level: str, job_level: str, expected: Decimal) -> None:
    fit = compute_fit(_profile(seniority=profile_level), _job(seniority=job_level))
    assert _comp(fit, "seniority").value == expected


@pytest.mark.parametrize("job_level", [None, "Rockstar", ""])
def test_unrecognised_or_unstated_seniority_not_scored(job_level: str | None) -> None:
    fit = compute_fit(_profile(), _job(seniority=job_level))
    assert _comp(fit, "seniority").scored is False


@pytest.mark.parametrize(
    ("prefs", "title", "expected"),
    [
        (("backend engineer",), "Senior Backend Engineer", Decimal("100.0")),
        (("data engineer",), "Senior Data Analyst", Decimal("50.0")),
        (("designer",), "Senior Backend Engineer", Decimal("0.0")),
    ],
)
def test_role_preference(prefs: tuple[str, ...], title: str, expected: Decimal) -> None:
    fit = compute_fit(_profile(role_preferences=prefs), _job(title=title))
    assert _comp(fit, "role").value == expected


@pytest.mark.parametrize(
    ("job_arr", "expected"),
    [
        (WorkArrangement.WORLDWIDE_REMOTE, Decimal("100.0")),
        (WorkArrangement.REMOTE_REGION_UNSTATED, Decimal("50.0")),
        (WorkArrangement.HYBRID, Decimal("0.0")),
        (WorkArrangement.UNKNOWN, None),
    ],
)
def test_arrangement_preference(job_arr: WorkArrangement, expected: Decimal | None) -> None:
    comp = _comp(compute_fit(_profile(), _job(work_arrangement=job_arr)), "arrangement")
    assert comp.value == expected
    assert comp.scored is (expected is not None)


def test_salary_rules() -> None:
    eur = SalaryRange(Decimal(200000), None, "EUR", "year")
    comp = _comp(compute_fit(_profile(), _job(salary=eur)), "salary")
    assert comp.scored is False  # no silent currency conversion
    only_min = SalaryRange(Decimal(120000), None, "USD", "year")
    assert _comp(compute_fit(_profile(), _job(salary=only_min)), "salary").value == Decimal("100.0")
    monthly = SalaryRange(Decimal(9000), Decimal(9000), "USD", "month")
    assert _comp(compute_fit(_profile(), _job(salary=monthly)), "salary").scored is False
    assert _comp(compute_fit(_profile(), _job(salary=None)), "salary").scored is False


def test_input_order_invariance() -> None:
    rng = random.Random(20261012)  # noqa: S311 - seeded shuffle, not crypto
    profile = _profile(
        skills=(Skill("Python"), Skill("SQL"), Skill("Docker"), Skill("aws")),
        role_preferences=("backend engineer", "platform engineer"),
    )
    job = _job()
    baseline = match(profile, job).canonical_json()
    for _ in range(20):
        skills = list(profile.skills)
        prefs = list(profile.role_preferences)
        job_skills = list(job.skills)
        rng.shuffle(skills)
        rng.shuffle(prefs)
        rng.shuffle(job_skills)
        p2 = _profile(skills=tuple(skills), role_preferences=tuple(prefs))
        j2 = _job(skills=tuple(job_skills))
        assert match(p2, j2).canonical_json() == baseline


def test_output_is_labelled_fit_and_never_a_probability() -> None:
    blob = match(_profile(), _job()).canonical_json().lower()
    data = json.loads(blob)
    assert "fit" in data
    for word in ("probability", "likelihood", "chance"):
        assert word not in blob


def test_short_common_words_never_match_in_posting_text() -> None:
    job = _job(skills=(), description_text="Ready to go! R&D team. Plan C.")
    profile = ProfileSnapshot(skills=(Skill("Go"), Skill("R"), Skill("C")))
    comp = _comp(compute_fit(profile, job), "skills")
    assert comp.scored is False
    assert comp.value is None


def test_short_skills_still_count_against_structured_tags_and_symbols_in_text() -> None:
    tagged = _job(skills=("go", "r"))
    profile = ProfileSnapshot(skills=(Skill("Go"), Skill("R")))
    assert _comp(compute_fit(profile, tagged), "skills").value == Decimal("100.0")
    text = _job(skills=(), description_text="Our backend is C# and F#.")
    sharp = ProfileSnapshot(skills=(Skill("C#"), Skill("Go")))
    comp = _comp(compute_fit(sharp, text), "skills")
    assert comp.matched == ("c#",)
    assert comp.value == Decimal("20.0")
