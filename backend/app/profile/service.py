"""Profile service (P1-T12; FR-PROF-1..4). Every function runs inside the caller's scoped
transaction (``scoped_transaction``) and takes the request's ``TenantScope``.

Rules: ``source`` is forced to ``user_entered`` (the request models forbid it); every write
that changes a confirmed fact or a preference increments ``users.profile_revision`` in the same
transaction (DATABASE_SCHEMA 3.1, 4); per-collection caps are enforced here (skills 200 per
DATABASE_SCHEMA 4; the other caps are this task's choice, recorded in docs/PROGRESS.md).
Salary needs currency and period together and is never converted (FR-PROF-2.2).
"""

from __future__ import annotations

import uuid
from typing import Any, Final

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from app.platform.errors import ErrorDetail, ValidationFailed
from app.platform.tenancy import TenantScope
from app.profile import repo
from app.profile.schemas import (
    COLLECTIONS,
    IN_MODELS,
    OUT_MODELS,
    PREFERENCE_FIELDS,
    REQUIRED_FIELDS,
    CompletenessOut,
    MissingOut,
    PreferencesOut,
    PreferencesPatch,
    ProfileOut,
)

CAPS: dict[str, int] = {
    "skills": 200,
    "experiences": 100,
    "educations": 50,
    "projects": 100,
    "credentials": 100,
    "links": 50,
}

# FR-PROF-4: inputs the matching engine reads (app/matching fit + eligibility) and what their
# absence does to a match. Order is the display order.
_IMPACT: Final = (
    ("skills", "Skill fit cannot be scored, so the fit score uses fewer components."),
    ("seniority", "Seniority fit is not scored."),
    ("role_preferences", "Role and title fit is not scored."),
    ("work_arrangements", "Work arrangement fit is not scored."),
    ("salary", "Salary fit is not scored."),
    ("current_country", "Location eligibility is reported as unknown."),
    (
        "target_countries",
        "Jobs in other countries cannot be checked against where you want to work.",
    ),
    ("relocation", "Onsite and hybrid roles abroad are reported as unknown eligibility."),
    ("sponsorship_needed", "Visa sponsorship eligibility is reported as unknown."),
    ("languages", "Language requirements are reported as unknown."),
)


def _invalid(field: str, code: str) -> ValidationFailed:
    return ValidationFailed(details=[ErrorDetail(field=field, code=code, message="Invalid value.")])


def _from_validation_error(exc: ValidationError) -> ValidationFailed:
    details = [
        ErrorDetail(
            field=".".join(str(p) for p in e["loc"]) or "body",
            code=str(e["type"]),
            message="Invalid value.",
        )
        for e in exc.errors()
    ]
    return ValidationFailed(details=details)


# --- Preferences -------------------------------------------------------------------------------


_LIST_FIELDS: Final = frozenset(
    {"role_preferences", "work_arrangements", "target_countries", "languages"}
)


def merge_preferences(current: PreferencesOut, patch: PreferencesPatch) -> PreferencesOut:
    """Apply a partial update: absent keys kept, null clears (lists become empty)."""
    merged = current.model_dump()
    for key in patch.model_fields_set:
        value = getattr(patch, key)
        if key in _LIST_FIELDS:
            value = list(dict.fromkeys(value)) if value is not None else []
        merged[key] = value
    out = PreferencesOut.model_validate(merged)
    has_bound = out.salary_min is not None or out.salary_max is not None
    has_currency = out.salary_currency is not None
    has_period = out.salary_period is not None
    if has_currency != has_period or has_bound != has_currency:
        raise _invalid("salary", "salary_requires_currency_and_period")
    low, high = out.salary_min, out.salary_max
    if low is not None and high is not None and low > high:
        raise _invalid("salary_min", "salary_min_above_max")
    return out


def completeness(prefs: PreferencesOut, counts: dict[str, int]) -> list[MissingOut]:
    present = {
        "skills": counts.get("skills", 0) > 0,
        "seniority": prefs.seniority is not None,
        "role_preferences": bool(prefs.role_preferences),
        "work_arrangements": bool(prefs.work_arrangements),
        "salary": prefs.salary_currency is not None,
        "current_country": prefs.current_country is not None,
        "target_countries": bool(prefs.target_countries),
        "relocation": prefs.relocation is not None,
        "sponsorship_needed": prefs.sponsorship_needed is not None,
        "languages": bool(prefs.languages),
    }
    return [MissingOut(field=f, impact=i) for f, i in _IMPACT if not present[f]]


def _preferences(session: Session, scope: TenantScope) -> PreferencesOut:
    row = repo.get_preferences(session, scope)
    return PreferencesOut() if row is None else PreferencesOut.model_validate(row)


def get_profile(session: Session, scope: TenantScope) -> ProfileOut:
    prefs = _preferences(session, scope)
    counts = repo.counts(session, scope)
    return ProfileOut(
        preferences=prefs,
        counts=counts,
        completeness=CompletenessOut(missing=completeness(prefs, counts)),
        profile_revision=repo.revision(session, scope),
    )


def update_preferences(session: Session, scope: TenantScope, patch: PreferencesPatch) -> ProfileOut:
    if patch.model_fields_set:
        merged = merge_preferences(_preferences(session, scope), patch)
        repo.upsert_preferences(session, scope, merged.model_dump(include=set(PREFERENCE_FIELDS)))
        repo.bump_revision(session, scope)
    return get_profile(session, scope)


# --- Facts --------------------------------------------------------------------------------------


def _out(collection: str, row: dict[str, Any]) -> BaseModel:
    return OUT_MODELS[collection].model_validate(row)


def list_facts(session: Session, scope: TenantScope, collection: str) -> list[BaseModel]:
    return [_out(collection, r) for r in repo.list_facts(session, scope, collection)]


def get_fact(
    session: Session, scope: TenantScope, collection: str, fact_id: uuid.UUID
) -> BaseModel:
    return _out(collection, repo.get_fact(session, scope, collection, fact_id))


def create_fact(session: Session, scope: TenantScope, collection: str, body: BaseModel) -> Any:
    # Review L6: bump the revision FIRST. The UPDATE takes the caller's ``users`` row lock, so
    # concurrent creates of the same user serialize and the cap count below cannot race; a
    # refused create rolls the bump back with everything else.
    repo.bump_revision(session, scope)
    if repo.count_facts(session, scope, collection) >= CAPS[collection]:
        raise _invalid(collection, "collection_cap_reached")
    values = repo.insert_values(collection, body.model_dump())
    row = repo.insert_fact(session, scope, collection, values)
    return _out(collection, row)


def update_fact(
    session: Session, scope: TenantScope, collection: str, fact_id: uuid.UUID, patch: BaseModel
) -> Any:
    current = repo.get_fact(session, scope, collection, fact_id)  # NotFound for others' ids
    changes = patch.model_dump(exclude_unset=True)
    for key, value in changes.items():
        if value is None and key in REQUIRED_FIELDS[collection]:
            raise _invalid(key, "required")
    merged = {k: current[k] for k in IN_MODELS[collection].model_fields} | changes
    try:
        validated = IN_MODELS[collection].model_validate(merged)
    except ValidationError as exc:
        raise _from_validation_error(exc) from None
    values = repo.insert_values(collection, validated.model_dump())
    row = repo.update_fact(session, scope, collection, fact_id, values)
    repo.bump_revision(session, scope)
    return _out(collection, row)


def delete_fact(session: Session, scope: TenantScope, collection: str, fact_id: uuid.UUID) -> None:
    repo.delete_fact(session, scope, collection, fact_id)
    repo.bump_revision(session, scope)


# --- Privacy hooks (P1-T21 EP-PRIV-03/04) -------------------------------------------------------


def export_user_data(session: Session, scope: TenantScope) -> dict[str, Any]:
    """Profile part of the user's export (JSON-ready)."""
    out: dict[str, Any] = {"preferences": _preferences(session, scope).model_dump(mode="json")}
    for collection in COLLECTIONS:
        out[collection] = [
            f.model_dump(mode="json") for f in list_facts(session, scope, collection)
        ]
    return out


def delete_user_data(session: Session, scope: TenantScope) -> None:
    """Remove the user's profile rows and bump the revision (match caches become stale)."""
    repo.delete_all(session, scope)
    repo.bump_revision(session, scope)
