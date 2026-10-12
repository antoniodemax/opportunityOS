"""Hard eligibility constraints, kept separate from fit (FR-MATCH-3, FR-MATCH-5; D3).

Each constraint is ``eligible``, ``ineligible``, ``unknown`` or ``not_applicable``. A constraint
is ``eligible`` only when the facts that decide it are present; missing or ambiguous data is
``unknown``, never ``eligible``. ``not_applicable`` is set only from a stated user fact (today:
``sponsorship_needed = 'no'``) and is ignored by ``overall``. ``overall`` is ``ineligible`` when
any constraint is, ``eligible`` when at least one constraint is ``eligible`` and every other one
is ``eligible`` or ``not_applicable``, else ``unknown``.

Constraints (fit-1):

- ``location``: worldwide remote is eligible for anyone. Country-restricted remote compares the
  stated country list, on-site and hybrid compare the countries of the job locations, against
  the profile's current country; a profile that is willing to relocate (``relocation = yes``)
  and targets one of those countries is also eligible. Outside the list: ineligible when
  relocation is ``no``; for country-restricted remote also when relocation is unstated;
  otherwise unknown. ``remote_region_unstated`` and
  ``unknown`` arrangements are always ``unknown``.
- ``sponsorship``: applies only when the user states ``sponsorship_needed`` = ``yes`` or
  ``unsure``; ``no`` gives ``not_applicable``; not stated gives ``unknown``. When it applies,
  ``unstated`` and ``unknown`` map to ``unknown`` (FR-MATCH-5.2a), and ``available`` /
  ``unavailable`` count only with a verbatim evidence quote and URL.
- ``language``: present only when the posting states required languages.

This is informational, not legal or immigration advice.
"""

from __future__ import annotations

from app.matching.types import (
    Constraint,
    ConstraintStatus,
    Eligibility,
    Evidence,
    NormalizedJob,
    ProfileSnapshot,
    SponsorshipStatus,
    WorkArrangement,
)

ELIGIBLE = ConstraintStatus.ELIGIBLE
INELIGIBLE = ConstraintStatus.INELIGIBLE
UNKNOWN = ConstraintStatus.UNKNOWN
NOT_APPLICABLE = ConstraintStatus.NOT_APPLICABLE


def _codes(values: tuple[str, ...] | list[str]) -> list[str]:
    return sorted({v.strip().upper() for v in values if v and v.strip()})


def _country_rule(
    profile: ProfileSnapshot,
    countries: list[str],
    evidence: tuple[Evidence, ...],
    *,
    residence_based: bool,
) -> Constraint:
    """``residence_based`` (country-restricted remote): a known current country outside the
    list is ineligible unless relocation is stated as yes/conditional. For on-site/hybrid an
    unstated relocation stays unknown, since moving is inherent to taking such a job."""
    joined = ", ".join(countries)
    current = (profile.current_country or "").strip().upper() or None
    if current is not None and current in countries:
        return Constraint("location", ELIGIBLE, evidence, f"you are based in {current}")
    targets = set(_codes(profile.target_countries))
    if profile.relocation == "yes":
        if targets & set(countries):
            return Constraint("location", ELIGIBLE, evidence, f"open to relocating to {joined}")
        if targets:
            return Constraint(
                "location", INELIGIBLE, evidence, f"job is limited to {joined}, not your targets"
            )
        return Constraint("location", UNKNOWN, evidence, "relocation targets not stated")
    if current is not None and (
        profile.relocation == "no" or (profile.relocation is None and residence_based)
    ):
        return Constraint("location", INELIGIBLE, evidence, f"job is limited to {joined}")
    if current is None:
        return Constraint("location", UNKNOWN, evidence, "your current country is not stated")
    return Constraint("location", UNKNOWN, evidence, "relocation willingness not decided")


def _location(profile: ProfileSnapshot, job: NormalizedJob) -> Constraint:
    arr = job.work_arrangement
    arr_ev = job.arrangement_evidence or Evidence(source="work_arrangement", quote=arr.value)
    if arr == WorkArrangement.WORLDWIDE_REMOTE:
        return Constraint("location", ELIGIBLE, (arr_ev,), "worldwide remote")
    if arr == WorkArrangement.UNKNOWN:
        return Constraint("location", UNKNOWN, (arr_ev,), "work arrangement unknown")
    if arr == WorkArrangement.REMOTE_REGION_UNSTATED:
        return Constraint("location", UNKNOWN, (arr_ev,), "remote, region unstated")
    if arr == WorkArrangement.COUNTRY_REMOTE:
        countries = _codes(job.country_restrictions)
        if not countries:
            return Constraint("location", UNKNOWN, (arr_ev,), "allowed countries not stated")
        ev: tuple[Evidence, ...] = (
            arr_ev,
            Evidence(source="country_restrictions", quote=", ".join(countries)),
        )
        return _country_rule(profile, countries, ev, residence_based=True)
    # on-site or hybrid
    located = sorted(
        (loc for loc in job.locations if loc.country_code and loc.country_code.strip()),
        key=lambda loc: (loc.raw, loc.country_code or ""),
    )
    countries = _codes([loc.country_code or "" for loc in located])
    if not countries:
        return Constraint("location", UNKNOWN, (arr_ev,), "job country not stated")
    ev = (arr_ev, *(Evidence(source="locations", quote=loc.raw) for loc in located))
    return _country_rule(profile, countries, ev, residence_based=False)


def _sponsorship(profile: ProfileSnapshot, job: NormalizedJob) -> Constraint:
    needed = profile.sponsorship_needed
    if needed == "no":
        return Constraint("sponsorship", NOT_APPLICABLE, (), "you stated you need no sponsorship")
    if needed not in ("yes", "unsure"):
        return Constraint("sponsorship", UNKNOWN, (), "your sponsorship need is not stated")
    status = job.sponsorship_status
    if status == SponsorshipStatus.UNSTATED:
        return Constraint("sponsorship", UNKNOWN, (), "the posting does not mention sponsorship")
    if status == SponsorshipStatus.UNKNOWN:
        return Constraint("sponsorship", UNKNOWN, (), "the posting is ambiguous about sponsorship")
    quote = job.sponsorship_evidence_quote
    url = job.sponsorship_evidence_url
    if quote is None or not quote.strip() or not url:
        return Constraint("sponsorship", UNKNOWN, (), "status given without a verbatim quote")
    ev = (Evidence(source="sponsorship_evidence_quote", quote=quote, url=url),)
    if status == SponsorshipStatus.AVAILABLE:
        return Constraint("sponsorship", ELIGIBLE, ev, "the posting offers sponsorship")
    if needed == "yes":
        return Constraint("sponsorship", INELIGIBLE, ev, "no sponsorship offered; you need it")
    return Constraint("sponsorship", UNKNOWN, ev, "no sponsorship offered; you are unsure")


def _language(profile: ProfileSnapshot, job: NormalizedJob) -> Constraint | None:
    required = sorted({" ".join(lang.casefold().split()) for lang in job.required_languages} - {""})
    if not required:
        return None
    ev = tuple(Evidence(source="required_languages", quote=lang) for lang in required)
    mine = {" ".join(lang.casefold().split()) for lang in profile.languages} - {""}
    if not mine:
        return Constraint("language", UNKNOWN, ev, "your languages are not stated")
    missing = [lang for lang in required if lang not in mine]
    if missing:
        return Constraint("language", INELIGIBLE, ev, "missing: " + ", ".join(missing))
    return Constraint("language", ELIGIBLE, ev, "")


def overall_status(constraints: tuple[Constraint, ...]) -> ConstraintStatus:
    statuses = {c.status for c in constraints}
    if INELIGIBLE in statuses:
        return INELIGIBLE
    if ELIGIBLE in statuses and statuses <= {ELIGIBLE, NOT_APPLICABLE}:
        return ELIGIBLE
    return UNKNOWN


def evaluate_eligibility(profile: ProfileSnapshot, job: NormalizedJob) -> Eligibility:
    language = _language(profile, job)
    constraints: tuple[Constraint, ...] = (_location(profile, job), _sponsorship(profile, job))
    if language is not None:
        constraints = (*constraints, language)
    return Eligibility(constraints=constraints, overall=overall_status(constraints))
