"""Hard eligibility, separate from fit (FR-MATCH-3 basic, FR-MATCH-5 sponsorship mapping)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from app.matching import (
    ConstraintStatus,
    Evidence,
    JobLocation,
    NormalizedJob,
    ProfileSnapshot,
    SalaryRange,
    Skill,
    SponsorshipStatus,
    WorkArrangement,
    evaluate_eligibility,
    match,
)

E = ConstraintStatus.ELIGIBLE
I = ConstraintStatus.INELIGIBLE  # noqa: E741
U = ConstraintStatus.UNKNOWN
NA = ConstraintStatus.NOT_APPLICABLE

QUOTE = "We sponsor visas for this role."
URL = "https://example.com/jobs/1"


def _status(profile: ProfileSnapshot, job: NormalizedJob, name: str) -> ConstraintStatus:
    elig = evaluate_eligibility(profile, job)
    (c,) = [c for c in elig.constraints if c.name == name]
    return c.status


def _job(**kw: object) -> NormalizedJob:
    base: dict[str, object] = {"title": "Engineer"}
    base.update(kw)
    return NormalizedJob(**base)  # type: ignore[arg-type]


CR = WorkArrangement.COUNTRY_REMOTE
ON = WorkArrangement.ONSITE
HY = WorkArrangement.HYBRID
WW = WorkArrangement.WORLDWIDE_REMOTE
RU = WorkArrangement.REMOTE_REGION_UNSTATED
UK_ = WorkArrangement.UNKNOWN
BERLIN = (JobLocation(raw="Berlin, Germany", country_code="DE"),)


@pytest.mark.parametrize(
    ("job_kw", "profile_kw", "expected"),
    [
        ({"work_arrangement": WW}, {}, E),
        ({"work_arrangement": RU}, {"current_country": "KE"}, U),
        ({"work_arrangement": UK_}, {"current_country": "KE"}, U),
        (
            {"work_arrangement": CR, "country_restrictions": ("US", "CA")},
            {"current_country": "CA"},
            E,
        ),
        ({"work_arrangement": CR, "country_restrictions": ("US",)}, {"current_country": "KE"}, I),
        ({"work_arrangement": CR, "country_restrictions": ("US",)}, {}, U),
        ({"work_arrangement": CR, "country_restrictions": ()}, {"current_country": "US"}, U),
        (
            {"work_arrangement": CR, "country_restrictions": ("US",)},
            {"current_country": "KE", "relocation": "yes", "target_countries": ("US",)},
            E,
        ),
        (
            {"work_arrangement": CR, "country_restrictions": ("US",)},
            {"current_country": "KE", "relocation": "conditional", "target_countries": ("US",)},
            U,
        ),
        ({"work_arrangement": ON, "locations": BERLIN}, {"current_country": "DE"}, E),
        (
            {"work_arrangement": HY, "locations": BERLIN},
            {"current_country": "KE", "relocation": "no"},
            I,
        ),
        ({"work_arrangement": ON, "locations": BERLIN}, {"current_country": "KE"}, U),
        (
            {"work_arrangement": ON, "locations": BERLIN},
            {"current_country": "KE", "relocation": "yes", "target_countries": ("DE",)},
            E,
        ),
        (
            {"work_arrangement": ON, "locations": BERLIN},
            {"current_country": "KE", "relocation": "yes", "target_countries": ("FR",)},
            I,
        ),
        (
            {"work_arrangement": ON, "locations": BERLIN},
            {"current_country": "KE", "relocation": "yes"},
            U,
        ),
        (
            {"work_arrangement": ON, "locations": (JobLocation(raw="Somewhere"),)},
            {"current_country": "DE"},
            U,
        ),
    ],
)
def test_location_rules(
    job_kw: dict[str, object], profile_kw: dict[str, object], expected: ConstraintStatus
) -> None:
    profile = ProfileSnapshot(**profile_kw)  # type: ignore[arg-type]
    assert _status(profile, _job(**job_kw), "location") == expected


@pytest.mark.parametrize("status", [SponsorshipStatus.UNSTATED, SponsorshipStatus.UNKNOWN])
@pytest.mark.parametrize("needed", [None, "yes", "unsure"])
def test_unstated_or_unknown_sponsorship_is_never_eligible(
    status: SponsorshipStatus, needed: str | None
) -> None:
    job = _job(sponsorship_status=status, sponsorship_evidence_quote=QUOTE)
    assert _status(ProfileSnapshot(sponsorship_needed=needed), job, "sponsorship") == U


@pytest.mark.parametrize(
    ("status", "quote", "needed", "expected"),
    [
        (SponsorshipStatus.AVAILABLE, QUOTE, "yes", E),
        (SponsorshipStatus.AVAILABLE, QUOTE, None, U),  # need not stated: missing data
        (SponsorshipStatus.AVAILABLE, QUOTE, "unsure", E),
        (SponsorshipStatus.AVAILABLE, None, "yes", U),  # D3: no verbatim quote, no claim
        (SponsorshipStatus.AVAILABLE, "   ", "yes", U),
        (SponsorshipStatus.UNAVAILABLE, QUOTE, "yes", I),
        (SponsorshipStatus.UNAVAILABLE, QUOTE, "no", NA),
        (SponsorshipStatus.AVAILABLE, QUOTE, "no", NA),
        (SponsorshipStatus.UNAVAILABLE, QUOTE, "unsure", U),
        (SponsorshipStatus.UNAVAILABLE, QUOTE, None, U),
        (SponsorshipStatus.UNAVAILABLE, None, "yes", U),
    ],
)
def test_evidence_backed_sponsorship(
    status: SponsorshipStatus, quote: str | None, needed: str | None, expected: ConstraintStatus
) -> None:
    job = _job(
        sponsorship_status=status, sponsorship_evidence_quote=quote, sponsorship_evidence_url=URL
    )
    assert _status(ProfileSnapshot(sponsorship_needed=needed), job, "sponsorship") == expected


@pytest.mark.parametrize("status", list(SponsorshipStatus))
def test_sponsorship_not_applicable_when_no_sponsorship_needed(status: SponsorshipStatus) -> None:
    job = _job(sponsorship_status=status)
    elig = evaluate_eligibility(ProfileSnapshot(sponsorship_needed="no"), job)
    (c,) = [c for c in elig.constraints if c.name == "sponsorship"]
    assert c.status == NA


def test_no_sponsorship_needed_worldwide_unstated_job_is_eligible() -> None:
    """A Jobicy-style job (worldwide remote, sponsorship unstated) can be overall eligible."""
    job = _job(work_arrangement=WW, sponsorship_status=SponsorshipStatus.UNSTATED)
    assert evaluate_eligibility(ProfileSnapshot(sponsorship_needed="no"), job).overall == E
    for needed in (None, "yes", "unsure"):
        assert evaluate_eligibility(ProfileSnapshot(sponsorship_needed=needed), job).overall == U


def test_sponsorship_evidence_carries_the_verbatim_quote() -> None:
    job = _job(
        sponsorship_status=SponsorshipStatus.AVAILABLE,
        sponsorship_evidence_quote=QUOTE,
        sponsorship_evidence_url=URL,
    )
    elig = evaluate_eligibility(ProfileSnapshot(sponsorship_needed="yes"), job)
    (c,) = [c for c in elig.constraints if c.name == "sponsorship"]
    assert c.evidence == (Evidence(source="sponsorship_evidence_quote", quote=QUOTE, url=URL),)


def test_language_constraint_only_when_stated() -> None:
    names = [c.name for c in evaluate_eligibility(ProfileSnapshot(), _job()).constraints]
    assert names == ["location", "sponsorship"]
    job = _job(required_languages=("German", "English"))
    assert _status(ProfileSnapshot(), job, "language") == U
    assert _status(ProfileSnapshot(languages=("english", "german")), job, "language") == E
    assert _status(ProfileSnapshot(languages=("English",)), job, "language") == I


def test_overall_rules() -> None:
    ww = _job(
        work_arrangement=WW,
        sponsorship_status=SponsorshipStatus.AVAILABLE,
        sponsorship_evidence_quote=QUOTE,
        sponsorship_evidence_url=URL,
    )
    assert evaluate_eligibility(ProfileSnapshot(), ww).overall == U  # need not stated
    assert evaluate_eligibility(ProfileSnapshot(sponsorship_needed="yes"), ww).overall == E
    unstated = _job(work_arrangement=WW)
    assert evaluate_eligibility(ProfileSnapshot(), unstated).overall == U
    ineligible = _job(work_arrangement=CR, country_restrictions=("US",))
    assert evaluate_eligibility(ProfileSnapshot(current_country="KE"), ineligible).overall == I


def test_high_fit_ineligible_is_flagged_and_eligibility_always_beside_fit() -> None:
    profile = ProfileSnapshot(
        skills=(Skill("python"),), current_country="KE", sponsorship_needed="no"
    )
    job = _job(
        skills=("python",),
        work_arrangement=CR,
        country_restrictions=("US",),
        salary=SalaryRange(Decimal(1), Decimal(2), "USD", "year"),
    )
    result = match(profile, job)
    assert result.fit.score == Decimal("100.0")
    assert result.fit.high_fit is True
    assert result.eligibility.overall == I
    assert result.high_fit_ineligible is True
    data = result.to_dict()
    assert set(data) == {"algo_version", "fit", "eligibility", "high_fit_ineligible"}
    assert data["eligibility"]["overall"] == "ineligible"
    failing = [c for c in data["eligibility"]["constraints"] if c["status"] == "ineligible"]
    assert [c["name"] for c in failing] == ["location"]


@pytest.mark.parametrize("bad", ["XX1", "USA", "", "  ", "k", "1A", "ké"])
def test_invalid_current_country_is_unknown_not_ineligible(bad: str) -> None:
    job = _job(work_arrangement=CR, country_restrictions=("US",))
    assert _status(ProfileSnapshot(current_country=bad), job, "location") == U
    onsite = _job(work_arrangement=ON, locations=BERLIN)
    assert _status(ProfileSnapshot(current_country=bad, relocation="no"), onsite, "location") == U


def test_unrecognised_job_country_code_is_unknown() -> None:
    job = _job(work_arrangement=CR, country_restrictions=("US", "Kenya"))
    assert _status(ProfileSnapshot(current_country="KE"), job, "location") == U


def test_unrecognised_enum_values_are_coerced_to_unknown() -> None:
    job = _job(work_arrangement="remote_everywhere", sponsorship_status="maybe")
    assert job.work_arrangement == WorkArrangement.UNKNOWN
    assert job.sponsorship_status == SponsorshipStatus.UNKNOWN
    assert _status(ProfileSnapshot(current_country="US"), job, "location") == U
    assert _status(ProfileSnapshot(sponsorship_needed="yes"), job, "sponsorship") == U
    # Valid strings are coerced to the enum, not rejected.
    assert _job(work_arrangement="hybrid").work_arrangement is WorkArrangement.HYBRID
    profile = ProfileSnapshot(work_arrangements=("onsite", "bogus"))  # type: ignore[arg-type]
    assert profile.work_arrangements == (WorkArrangement.ONSITE, WorkArrangement.UNKNOWN)


def test_bypassed_coercion_still_fails_closed() -> None:
    """Defence in depth: even a raw string forced past __post_init__ never reaches eligible."""
    job = _job()
    object.__setattr__(job, "work_arrangement", "teleport")
    object.__setattr__(job, "sponsorship_status", "maybe")
    object.__setattr__(job, "sponsorship_evidence_quote", QUOTE)
    object.__setattr__(job, "sponsorship_evidence_url", URL)
    profile = ProfileSnapshot(current_country="US", sponsorship_needed="yes")
    assert _status(profile, job, "location") == U
    assert _status(profile, job, "sponsorship") == U
