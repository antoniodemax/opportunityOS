"""Hypothesis property tests (TEST_STRATEGY 7; FR-MATCH-2.2, FR-MATCH-3.1, 3.3, 5.2a)."""

from __future__ import annotations

import dataclasses
from decimal import Decimal

from app.matching import (
    ConstraintStatus,
    JobLocation,
    NormalizedJob,
    ProfileSnapshot,
    SalaryRange,
    Skill,
    SponsorshipStatus,
    WorkArrangement,
    compute_fit,
    evaluate_eligibility,
    match,
)
from hypothesis import given, settings
from hypothesis import strategies as st

COUNTRIES = ["US", "CA", "DE", "KE", "GB"]
SKILLS = ["python", "sql", "go", "rust", "aws", "docker", "c++"]
LEVELS = [None, "intern", "junior", "mid", "senior", "lead", "principal", "executive", "Sr.", "??"]
WORDS = ["backend", "data", "engineer", "analyst", "platform", "designer"]
LANGS = ["english", "german", "swahili"]

opt_country = st.none() | st.sampled_from(COUNTRIES)
countries = st.lists(st.sampled_from(COUNTRIES), unique=True, max_size=3).map(tuple)


@st.composite
def salaries(draw: st.DrawFn) -> SalaryRange | None:
    if draw(st.booleans()):
        return None
    lo = draw(st.none() | st.integers(0, 300_000))
    hi = draw(st.none() | st.integers(0, 300_000))
    if lo is not None and hi is not None and lo > hi:
        lo, hi = hi, lo
    return SalaryRange(
        minimum=None if lo is None else Decimal(lo),
        maximum=None if hi is None else Decimal(hi),
        currency=draw(st.sampled_from(["USD", "EUR"])),
        period=draw(st.sampled_from(["year", "month"])),
    )


@st.composite
def profiles(draw: st.DrawFn) -> ProfileSnapshot:
    return ProfileSnapshot(
        skills=tuple(Skill(s) for s in draw(st.lists(st.sampled_from(SKILLS), unique=True))),
        seniority=draw(st.sampled_from(LEVELS)),
        role_preferences=tuple(
            " ".join(p)
            for p in draw(
                st.lists(st.lists(st.sampled_from(WORDS), min_size=1, max_size=2), max_size=2)
            )
        ),
        work_arrangements=tuple(
            draw(
                st.lists(
                    st.sampled_from(
                        [
                            WorkArrangement.WORLDWIDE_REMOTE,
                            WorkArrangement.COUNTRY_REMOTE,
                            WorkArrangement.HYBRID,
                            WorkArrangement.ONSITE,
                        ]
                    ),
                    unique=True,
                )
            )
        ),
        salary=draw(salaries()),
        target_countries=draw(countries),
        current_country=draw(opt_country),
        relocation=draw(st.sampled_from([None, "yes", "no", "conditional"])),
        sponsorship_needed=draw(st.sampled_from([None, "yes", "no", "unsure"])),
        languages=tuple(draw(st.lists(st.sampled_from(LANGS), unique=True, max_size=2))),
    )


@st.composite
def jobs(draw: st.DrawFn) -> NormalizedJob:
    locs = draw(
        st.lists(
            st.builds(JobLocation, raw=st.just("somewhere"), country_code=opt_country), max_size=2
        )
    )
    return NormalizedJob(
        title=" ".join(draw(st.lists(st.sampled_from([*WORDS, "senior"]), min_size=1, max_size=4))),
        description_text=draw(
            st.none() | st.sampled_from(["We use Python and Go.", "SQL, AWS", ""])
        ),
        skills=tuple(draw(st.lists(st.sampled_from(SKILLS), unique=True, max_size=4))),
        seniority=draw(st.sampled_from(LEVELS)),
        work_arrangement=draw(st.sampled_from(list(WorkArrangement))),
        country_restrictions=draw(countries),
        locations=tuple(locs),
        salary=draw(salaries()),
        sponsorship_status=draw(st.sampled_from(list(SponsorshipStatus))),
        sponsorship_evidence_quote=draw(st.none() | st.just("We sponsor visas.")),
        sponsorship_evidence_url=draw(st.none() | st.just("https://example.com/j")),
        required_languages=tuple(draw(st.lists(st.sampled_from(LANGS), unique=True, max_size=2))),
    )


# Inputs owned by eligibility only; fit never reads them (FR-MATCH-3.1 independence).
PROFILE_ELIGIBILITY_REMOVALS = {
    "target_countries": (),
    "current_country": None,
    "relocation": None,
    "sponsorship_needed": None,
    "languages": (),
}
JOB_ELIGIBILITY_REMOVALS = {
    "country_restrictions": (),
    "locations": (),
    "sponsorship_status": SponsorshipStatus.UNSTATED,
    "sponsorship_evidence_quote": None,
    "sponsorship_evidence_url": None,
}

E = ConstraintStatus.ELIGIBLE
FAST = settings(max_examples=300, deadline=None)


@FAST
@given(profiles(), jobs())
def test_score_bounds_and_not_scored_excluded(profile: ProfileSnapshot, job: NormalizedJob) -> None:
    fit = compute_fit(profile, job)
    scored = tuple(c.name for c in fit.components if c.scored)
    assert fit.scored_components == scored
    for c in fit.components:
        assert (c.value is None) is (not c.scored)
        if c.value is not None:
            assert Decimal(0) <= c.value <= Decimal(100)
    if not scored:
        assert fit.score is None
    else:
        assert fit.score is not None
        assert Decimal(0) <= fit.score <= Decimal(100)
        assert fit.score == fit.score.quantize(Decimal("0.1"))
        assert fit.high_fit is (fit.score >= Decimal(70))


@FAST
@given(profiles(), jobs())
def test_unstated_or_unknown_sponsorship_never_eligible(
    profile: ProfileSnapshot, job: NormalizedJob
) -> None:
    for status in (SponsorshipStatus.UNSTATED, SponsorshipStatus.UNKNOWN):
        j = dataclasses.replace(job, sponsorship_status=status)
        (c,) = [c for c in evaluate_eligibility(profile, j).constraints if c.name == "sponsorship"]
        if profile.sponsorship_needed == "no":
            assert c.status == ConstraintStatus.NOT_APPLICABLE
        else:  # 'yes', 'unsure' or not stated: FR-MATCH-5.2a
            assert c.status == ConstraintStatus.UNKNOWN
            assert evaluate_eligibility(profile, j).overall != E


@FAST
@given(profiles(), jobs())
def test_sponsorship_applicability(profile: ProfileSnapshot, job: NormalizedJob) -> None:
    def spons(p: ProfileSnapshot) -> ConstraintStatus:
        (c,) = [c for c in evaluate_eligibility(p, job).constraints if c.name == "sponsorship"]
        return c.status

    assert spons(dataclasses.replace(profile, sponsorship_needed="no")) == (
        ConstraintStatus.NOT_APPLICABLE
    )
    # Missing need is never eligible, whatever the job says.
    assert spons(dataclasses.replace(profile, sponsorship_needed=None)) == ConstraintStatus.UNKNOWN
    # not_applicable is reserved for the stated 'no'.
    for needed in ("yes", "unsure"):
        assert spons(dataclasses.replace(profile, sponsorship_needed=needed)) != (
            ConstraintStatus.NOT_APPLICABLE
        )


@FAST
@given(profiles(), jobs())
def test_overall_is_eligible_only_if_every_constraint_is(
    profile: ProfileSnapshot, job: NormalizedJob
) -> None:
    elig = evaluate_eligibility(profile, job)
    statuses = [c.status for c in elig.constraints]
    if ConstraintStatus.INELIGIBLE in statuses:
        assert elig.overall == ConstraintStatus.INELIGIBLE
    elif E in statuses and all(s in (E, ConstraintStatus.NOT_APPLICABLE) for s in statuses):
        assert elig.overall == E
    else:
        assert elig.overall == ConstraintStatus.UNKNOWN


@FAST
@given(profiles(), jobs())
def test_missing_required_facts_are_never_eligible(
    profile: ProfileSnapshot, job: NormalizedJob
) -> None:
    def status(p: ProfileSnapshot, j: NormalizedJob, name: str) -> ConstraintStatus | None:
        found = [c.status for c in evaluate_eligibility(p, j).constraints if c.name == name]
        return found[0] if found else None

    # Job arrangement missing or region unstated: location can never be eligible.
    for arr in (WorkArrangement.UNKNOWN, WorkArrangement.REMOTE_REGION_UNSTATED):
        assert status(profile, dataclasses.replace(job, work_arrangement=arr), "location") != E
    # Country-restricted remote without the country list, on-site/hybrid without a country.
    cr = dataclasses.replace(
        job, work_arrangement=WorkArrangement.COUNTRY_REMOTE, country_restrictions=()
    )
    assert status(profile, cr, "location") != E
    for arr in (WorkArrangement.ONSITE, WorkArrangement.HYBRID):
        no_country = dataclasses.replace(
            job, work_arrangement=arr, locations=(JobLocation(raw="somewhere"),)
        )
        assert status(profile, no_country, "location") != E
    # Profile has no location facts at all: only worldwide remote can be eligible.
    bare = dataclasses.replace(profile, current_country=None, relocation=None, target_countries=())
    if job.work_arrangement != WorkArrangement.WORLDWIDE_REMOTE:
        assert status(bare, job, "location") != E
    # Evidence quote missing: sponsorship cannot be eligible.
    assert (
        status(profile, dataclasses.replace(job, sponsorship_evidence_quote=None), "sponsorship")
        != E
    )
    # Stated language requirement with no profile languages.
    if job.required_languages:
        assert status(dataclasses.replace(profile, languages=()), job, "language") != E


@FAST
@given(profiles(), jobs())
def test_removing_information_never_moves_a_status_to_eligible(
    profile: ProfileSnapshot, job: NormalizedJob
) -> None:
    before = {c.name: c.status for c in evaluate_eligibility(profile, job).constraints}
    variants = [
        (dataclasses.replace(profile, **{k: v}), job)
        for k, v in PROFILE_ELIGIBILITY_REMOVALS.items()
    ]
    variants += [
        (profile, dataclasses.replace(job, **{k: v})) for k, v in JOB_ELIGIBILITY_REMOVALS.items()
    ]
    variants.append((profile, dataclasses.replace(job, work_arrangement=WorkArrangement.UNKNOWN)))
    variants.append(
        (
            profile,
            dataclasses.replace(
                job, locations=tuple(JobLocation(raw=loc.raw) for loc in job.locations)
            ),
        )
    )
    for p, j in variants:
        after = {c.name: c.status for c in evaluate_eligibility(p, j).constraints}
        for name, status in after.items():
            if status == E:
                assert before.get(name) == E, (name, before, after)
            if status == ConstraintStatus.NOT_APPLICABLE:
                assert before.get(name) == ConstraintStatus.NOT_APPLICABLE, (name, before, after)
        if evaluate_eligibility(p, j).overall == E:
            assert evaluate_eligibility(profile, job).overall == E


@FAST
@given(profiles(), jobs(), profiles(), jobs())
def test_fit_and_eligibility_are_independent(
    profile: ProfileSnapshot, job: NormalizedJob, other_p: ProfileSnapshot, other_j: NormalizedJob
) -> None:
    base = match(profile, job)
    # Swap in eligibility-only inputs from another draw: fit is unchanged.
    p_elig = dataclasses.replace(
        profile, **{k: getattr(other_p, k) for k in PROFILE_ELIGIBILITY_REMOVALS}
    )
    j_elig = dataclasses.replace(
        job,
        required_languages=other_j.required_languages,
        **{k: getattr(other_j, k) for k in JOB_ELIGIBILITY_REMOVALS},
    )
    assert match(p_elig, j_elig).fit == base.fit
    # Swap in fit-only inputs: eligibility is unchanged.
    fit_profile_fields = ("skills", "seniority", "role_preferences", "work_arrangements", "salary")
    fit_job_fields = ("title", "description_text", "skills", "seniority", "salary")
    p_fit = dataclasses.replace(profile, **{k: getattr(other_p, k) for k in fit_profile_fields})
    j_fit = dataclasses.replace(job, **{k: getattr(other_j, k) for k in fit_job_fields})
    assert match(p_fit, j_fit).eligibility == base.eligibility


@FAST
@given(profiles(), jobs(), st.sampled_from(SKILLS))
def test_adding_a_skill_never_lowers_the_skills_component(
    profile: ProfileSnapshot, job: NormalizedJob, extra: str
) -> None:
    def skills_value(p: ProfileSnapshot) -> Decimal:
        (c,) = [c for c in compute_fit(p, job).components if c.name == "skills"]
        return c.value if c.value is not None else Decimal(-1)

    more = dataclasses.replace(profile, skills=(*profile.skills, Skill(extra.upper())))
    assert skills_value(more) >= skills_value(profile)


@FAST
@given(profiles(), jobs(), st.randoms(use_true_random=False))
def test_input_order_never_changes_the_output(
    profile: ProfileSnapshot, job: NormalizedJob, rnd: object
) -> None:
    import random

    assert isinstance(rnd, random.Random)

    def shuffled(t: tuple[object, ...]) -> tuple[object, ...]:
        items = list(t)
        rnd.shuffle(items)
        return tuple(items)

    p2 = dataclasses.replace(
        profile,
        skills=shuffled(profile.skills),
        role_preferences=shuffled(profile.role_preferences),
        work_arrangements=shuffled(profile.work_arrangements),
        target_countries=shuffled(profile.target_countries),
        languages=shuffled(profile.languages),
    )
    j2 = dataclasses.replace(
        job,
        skills=shuffled(job.skills),
        country_restrictions=shuffled(job.country_restrictions),
        locations=shuffled(job.locations),
        required_languages=shuffled(job.required_languages),
    )
    assert match(p2, j2).canonical_json() == match(profile, job).canonical_json()


VALID_ARRANGEMENTS = {a.value for a in WorkArrangement}
VALID_SPONSORSHIP = {s.value for s in SponsorshipStatus}


@FAST
@given(profiles(), jobs(), st.text(max_size=20), st.text(max_size=20))
def test_unrecognised_values_are_never_eligible(
    profile: ProfileSnapshot, job: NormalizedJob, arrangement: str, sponsorship: str
) -> None:
    def statuses(j: NormalizedJob) -> dict[str, ConstraintStatus]:
        return {c.name: c.status for c in evaluate_eligibility(profile, j).constraints}

    # Through the constructor (coerced in __post_init__).
    built = dataclasses.replace(job, work_arrangement=arrangement, sponsorship_status=sponsorship)
    if arrangement not in VALID_ARRANGEMENTS:
        assert built.work_arrangement == WorkArrangement.UNKNOWN
        assert statuses(built)["location"] != E
    if sponsorship not in VALID_SPONSORSHIP:
        assert built.sponsorship_status == SponsorshipStatus.UNKNOWN
        assert statuses(built)["sponsorship"] != E
    # Forced past the constructor: the rules themselves still fail closed.
    forced = dataclasses.replace(job)
    object.__setattr__(forced, "work_arrangement", arrangement)
    object.__setattr__(forced, "sponsorship_status", sponsorship)
    if arrangement not in VALID_ARRANGEMENTS:
        assert statuses(forced)["location"] != E
    if sponsorship not in VALID_SPONSORSHIP:
        assert statuses(forced)["sponsorship"] != E


@FAST
@given(profiles(), jobs(), st.text(max_size=4))
def test_invalid_current_country_is_never_ineligible_or_eligible_by_itself(
    profile: ProfileSnapshot, job: NormalizedJob, bad: str
) -> None:
    if len(bad) == 2 and bad.isascii() and bad.isalpha():
        return
    p = dataclasses.replace(profile, current_country=bad)
    p_none = dataclasses.replace(profile, current_country=None)
    loc = {c.name: c.status for c in evaluate_eligibility(p, job).constraints}["location"]
    ref = {c.name: c.status for c in evaluate_eligibility(p_none, job).constraints}["location"]
    assert loc == ref  # an invalid code is treated exactly like a missing one
