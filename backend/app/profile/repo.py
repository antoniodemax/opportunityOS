"""Profile SQL (P1-T12; DATABASE_SCHEMA 4). Every function takes ``scope: TenantScope`` and filters
with ``owned_by``; RLS (``app.user_id`` set from the same principal) is the backstop.

``confirmed_facts`` is the ONLY read path for matching and drafting (FR-PROF-3.2): it returns
preferences plus facts whose ``source`` is ``user_entered`` or ``confirmed_from_extraction``.
"""

from __future__ import annotations

import uuid
from typing import Any, Final

from sqlalchemy import Table, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.identity.models import User
from app.matching.types import (
    CONFIRMED_SOURCES,
    FactSource,
    ProfileSnapshot,
    SalaryRange,
    Skill,
    WorkArrangement,
)
from app.platform.errors import Conflict, NotFound
from app.platform.tenancy import TenantScope, owned_by
from app.profile.models import FACT_MODELS, Profile
from app.profile.schemas import COLLECTIONS, FACT_FIELDS, PREFERENCE_FIELDS

_PROFILES: Final[Table] = Profile.__table__  # type: ignore[assignment]
_USERS: Final[Table] = User.__table__  # type: ignore[assignment]
_FACTS: Final[dict[str, Table]] = {c: m.__table__ for c, m in FACT_MODELS.items()}  # type: ignore[attr-defined]
_FACT_COLUMNS: Final = ("id", "source", "created_at", "updated_at")
_CONFIRMED: Final = tuple(s.value for s in CONFIRMED_SOURCES)


def _fact_table(collection: str) -> Table:
    try:
        return _FACTS[collection]
    except KeyError:
        raise NotFound() from None


def _fact_select(t: Table, collection: str) -> Any:
    return select(*(t.c[n] for n in (*_FACT_COLUMNS, *FACT_FIELDS[collection])))


# --- Preferences (profiles, 1:1) ---------------------------------------------------------------


def get_preferences(session: Session, scope: TenantScope) -> dict[str, Any] | None:
    row = (
        session.execute(
            select(*(_PROFILES.c[n] for n in PREFERENCE_FIELDS)).where(
                owned_by(_PROFILES.c.user_id, scope)
            )
        )
        .mappings()
        .first()
    )
    return None if row is None else dict(row)


def upsert_preferences(session: Session, scope: TenantScope, values: dict[str, Any]) -> None:
    stmt = pg_insert(_PROFILES).values(user_id=scope.user_id, **values)
    stmt = stmt.on_conflict_do_update(
        index_elements=[_PROFILES.c.user_id],
        set_={**{k: stmt.excluded[k] for k in values}, "updated_at": func.now()},
        where=owned_by(_PROFILES.c.user_id, scope),
    )
    session.execute(stmt)


# Single-row scoped paths on ``profiles`` (cross-user matrix; the row key is the owner's id).


def get_profile_row(session: Session, scope: TenantScope, owner_id: uuid.UUID) -> uuid.UUID:
    found = session.execute(
        select(_PROFILES.c.user_id).where(
            _PROFILES.c.user_id == owner_id, owned_by(_PROFILES.c.user_id, scope)
        )
    ).scalar_one_or_none()
    if found is None:
        raise NotFound()
    return uuid.UUID(str(found))


def touch_profile_row(session: Session, scope: TenantScope, owner_id: uuid.UUID) -> None:
    result = session.execute(
        update(_PROFILES)
        .where(_PROFILES.c.user_id == owner_id, owned_by(_PROFILES.c.user_id, scope))
        .values(headline="changed", updated_at=func.now())
        .returning(_PROFILES.c.user_id)
    )
    if result.first() is None:
        raise NotFound()


def delete_profile_row(session: Session, scope: TenantScope, owner_id: uuid.UUID) -> None:
    result = session.execute(
        delete(_PROFILES)
        .where(_PROFILES.c.user_id == owner_id, owned_by(_PROFILES.c.user_id, scope))
        .returning(_PROFILES.c.user_id)
    )
    if result.first() is None:
        raise NotFound()


# --- Facts --------------------------------------------------------------------------------------


def counts(session: Session, scope: TenantScope) -> dict[str, int]:
    out: dict[str, int] = {}
    for collection in COLLECTIONS:
        t = _FACTS[collection]
        out[collection] = int(
            session.execute(
                select(func.count()).select_from(t).where(owned_by(t.c.user_id, scope))
            ).scalar_one()
        )
    return out


def count_facts(session: Session, scope: TenantScope, collection: str) -> int:
    t = _fact_table(collection)
    return int(
        session.execute(
            select(func.count()).select_from(t).where(owned_by(t.c.user_id, scope))
        ).scalar_one()
    )


def list_facts(session: Session, scope: TenantScope, collection: str) -> list[dict[str, Any]]:
    t = _fact_table(collection)
    rows = session.execute(
        _fact_select(t, collection)
        .where(owned_by(t.c.user_id, scope))
        .order_by(t.c.created_at, t.c.id)
    ).mappings()
    return [dict(r) for r in rows]


def get_fact(
    session: Session, scope: TenantScope, collection: str, fact_id: uuid.UUID
) -> dict[str, Any]:
    t = _fact_table(collection)
    row = (
        session.execute(
            _fact_select(t, collection).where(t.c.id == fact_id, owned_by(t.c.user_id, scope))
        )
        .mappings()
        .first()
    )
    if row is None:
        raise NotFound()
    return dict(row)


def insert_fact(
    session: Session, scope: TenantScope, collection: str, values: dict[str, Any]
) -> dict[str, Any]:
    """Insert one fact for the scope's user. ``source`` is always ``user_entered`` here."""
    t = _fact_table(collection)
    stmt = (
        pg_insert(t)
        .values(id=uuid.uuid4(), user_id=scope.user_id, source="user_entered", **values)
        .on_conflict_do_nothing()
        .returning(*(t.c[n] for n in (*_FACT_COLUMNS, *FACT_FIELDS[collection])))
    )
    row = session.execute(stmt).mappings().first()
    if row is None:  # unique (user_id, lower(name)) or (user_id, url)
        raise Conflict()
    return dict(row)


def update_fact(
    session: Session,
    scope: TenantScope,
    collection: str,
    fact_id: uuid.UUID,
    values: dict[str, Any],
) -> dict[str, Any]:
    t = _fact_table(collection)
    stmt = (
        update(t)
        .where(t.c.id == fact_id, owned_by(t.c.user_id, scope))
        .values(**values, updated_at=func.now())
        .returning(*(t.c[n] for n in (*_FACT_COLUMNS, *FACT_FIELDS[collection])))
    )
    try:
        row = session.execute(stmt).mappings().first()
    except IntegrityError as exc:  # the transaction is rolled back by the caller's unit
        raise Conflict() from exc
    if row is None:
        raise NotFound()
    return dict(row)


def delete_fact(session: Session, scope: TenantScope, collection: str, fact_id: uuid.UUID) -> None:
    t = _fact_table(collection)
    result = session.execute(
        delete(t).where(t.c.id == fact_id, owned_by(t.c.user_id, scope)).returning(t.c.id)
    )
    if result.first() is None:
        raise NotFound()


def delete_all(session: Session, scope: TenantScope) -> None:
    """Remove every profile row of the scope's user (``delete_user_data`` hook, P1-T21)."""
    for t in _FACTS.values():
        session.execute(delete(t).where(owned_by(t.c.user_id, scope)))
    session.execute(delete(_PROFILES).where(owned_by(_PROFILES.c.user_id, scope)))


# --- users.profile_revision (DATABASE_SCHEMA 3.1, 4) --------------------------------------------


def bump_revision(session: Session, scope: TenantScope) -> int:
    """Increment ``users.profile_revision`` in the caller's transaction; returns the new value."""
    value = session.execute(
        update(_USERS)
        .where(owned_by(_USERS.c.id, scope))
        .values(profile_revision=_USERS.c.profile_revision + 1, updated_at=func.now())
        .returning(_USERS.c.profile_revision)
    ).scalar_one_or_none()
    if value is None:
        raise NotFound()
    return int(value)


def revision(session: Session, scope: TenantScope) -> int:
    value = session.execute(
        select(_USERS.c.profile_revision).where(owned_by(_USERS.c.id, scope))
    ).scalar_one_or_none()
    if value is None:
        raise NotFound()
    return int(value)


# --- Matching input view (FR-PROF-3.2) ----------------------------------------------------------


def confirmed_facts(session: Session, scope: TenantScope) -> ProfileSnapshot:
    """The single read path for ``matching``/``applications``: confirmed facts only."""
    prefs = get_preferences(session, scope) or {}
    skills_t = _FACTS["skills"]
    skill_rows = session.execute(
        select(skills_t.c.name, skills_t.c.source)
        .where(owned_by(skills_t.c.user_id, scope), skills_t.c.source.in_(_CONFIRMED))
        .order_by(skills_t.c.created_at, skills_t.c.id)
    ).all()
    salary = None
    if prefs.get("salary_currency") and prefs.get("salary_period"):
        salary = SalaryRange(
            minimum=prefs.get("salary_min"),
            maximum=prefs.get("salary_max"),
            currency=str(prefs["salary_currency"]),
            period=str(prefs["salary_period"]),
        )
    return ProfileSnapshot(
        skills=tuple(Skill(name=r[0], source=FactSource(r[1])) for r in skill_rows),
        seniority=prefs.get("seniority"),
        role_preferences=tuple(prefs.get("role_preferences") or ()),
        work_arrangements=tuple(WorkArrangement(a) for a in prefs.get("work_arrangements") or ()),
        salary=salary,
        target_countries=tuple(prefs.get("target_countries") or ()),
        current_country=prefs.get("current_country"),
        relocation=prefs.get("relocation"),
        sponsorship_needed=prefs.get("sponsorship_needed"),
        languages=tuple(prefs.get("languages") or ()),
    )


def insert_values(collection: str, values: dict[str, Any]) -> dict[str, Any]:
    """Only the collection's own columns (defensive: never ``source``/``user_id``/``id``)."""
    return {k: v for k, v in values.items() if k in FACT_FIELDS[collection]}
