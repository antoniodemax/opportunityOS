"""Jobs SQL for the API (P1-T19/T20; DATABASE_SCHEMA 5.3-5.7, ADR 0008).

Every function takes ``scope: TenantScope``: job rows are global (class G) but every read joins
the caller's own ``job_user_states`` row, and states, reports and the match cache are class C
(filtered with ``owned_by``; RLS on ``app.user_id`` is the backstop). Filter and sort columns
come from fixed expressions; every value is a bind parameter (FR-DISC-4.4). Search is Postgres
full-text (``websearch_to_tsquery('simple', :q)`` against the GIN-indexed ``search_tsv``).

Visibility (DATABASE_SCHEMA 5.3), used by every read: source enabled AND not taken down AND not
expired AND no tombstone. "May be closed": explicit ``closed_at``, or missing from >= 2 full
passes, or unseen for >= 8 days (FR-DISC-3.2); hidden unless ``include_closed``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import (
    ColumnElement,
    Select,
    Table,
    and_,
    delete,
    exists,
    func,
    literal,
    or_,
    select,
    text,
    tuple_,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.identity.models import User
from app.jobs.models import (
    Job,
    JobReport,
    JobTombstone,
    JobUserState,
    MatchResultRow,
    Source,
)
from app.platform.errors import Conflict, NotFound, RateLimited
from app.platform.tenancy import TenantScope, owned_by

_JOBS: Final[Table] = Job.__table__  # type: ignore[assignment]
_SOURCES: Final[Table] = Source.__table__  # type: ignore[assignment]
_TOMBSTONES: Final[Table] = JobTombstone.__table__  # type: ignore[assignment]
_STATES: Final[Table] = JobUserState.__table__  # type: ignore[assignment]
_REPORTS: Final[Table] = JobReport.__table__  # type: ignore[assignment]
_MATCHES: Final[Table] = MatchResultRow.__table__  # type: ignore[assignment]
_USERS: Final[Table] = User.__table__  # type: ignore[assignment]

REPORTS_PER_DAY: Final = 20  # per user, rolling 24 hours (review M3)
SORT_KEY: Final = func.coalesce(_JOBS.c.posted_at, _JOBS.c.fetched_at)
MAY_BE_CLOSED: Final[ColumnElement[bool]] = or_(
    _JOBS.c.closed_at.is_not(None),
    _JOBS.c.missed_refreshes >= 2,
    _JOBS.c.last_seen_at < func.now() - text("interval '8 days'"),
)

JOB_COLUMNS: Final = (
    _JOBS.c.id,
    _JOBS.c.title,
    _JOBS.c.company,
    _JOBS.c.locations,
    _JOBS.c.work_arrangement,
    _JOBS.c.arrangement_evidence,
    _JOBS.c.country_restrictions,
    _JOBS.c.seniority,
    _JOBS.c.employment_type,
    _JOBS.c.salary_min,
    _JOBS.c.salary_max,
    _JOBS.c.salary_currency,
    _JOBS.c.salary_period,
    _JOBS.c.canonical_url,
    _JOBS.c.apply_url,
    _JOBS.c.sponsorship_status,
    _JOBS.c.sponsorship_evidence_quote,
    _JOBS.c.sponsorship_evidence_url,
    _JOBS.c.posted_at,
    _JOBS.c.fetched_at,
    _JOBS.c.last_seen_at,
    _JOBS.c.raw_hash,
    _JOBS.c.description_text,
    MAY_BE_CLOSED.label("may_be_closed"),
    SORT_KEY.label("sort_key"),
    _SOURCES.c.key.label("source_key"),
    _SOURCES.c.name.label("source_name"),
    _SOURCES.c.attribution_text.label("source_attribution"),
    _SOURCES.c.last_success_at.label("source_last_success_at"),
    (func.now() - _SOURCES.c.last_success_at > text("interval '24 hours'")).label("source_late"),
    (func.now() - _JOBS.c.last_seen_at > text("interval '48 hours'")).label("seen_late"),
    _STATES.c.saved_at,
    _STATES.c.dismissed_at,
)


@dataclass(frozen=True, slots=True)
class JobFilters:
    q: str | None = None
    company: str | None = None
    work_arrangement: tuple[str, ...] = ()
    country: tuple[str, ...] = ()
    seniority: str | None = None
    has_salary: bool | None = None
    posted_within_days: int | None = None
    source: tuple[str, ...] = ()
    state: str = "hidden_dismissed"
    include_closed: bool = False


def _visible() -> ColumnElement[bool]:
    return and_(
        _SOURCES.c.enabled.is_(True),
        _JOBS.c.taken_down_at.is_(None),
        or_(_JOBS.c.expires_at.is_(None), _JOBS.c.expires_at > func.now()),
        ~exists().where(
            _TOMBSTONES.c.source_id == _JOBS.c.source_id,
            _TOMBSTONES.c.source_job_id == _JOBS.c.source_job_id,
        ),
    )


def _base(scope: TenantScope) -> Select[Any]:
    joined = _JOBS.join(_SOURCES, _SOURCES.c.id == _JOBS.c.source_id).outerjoin(
        _STATES, and_(_STATES.c.job_id == _JOBS.c.id, owned_by(_STATES.c.user_id, scope))
    )
    return select(*JOB_COLUMNS).select_from(joined).where(_visible())


def _filtered(scope: TenantScope, f: JobFilters) -> Select[Any]:
    stmt = _base(scope)
    if f.q:
        stmt = stmt.where(_JOBS.c.search_tsv.op("@@")(func.websearch_to_tsquery("simple", f.q)))
    if f.company:
        stmt = stmt.where(func.lower(_JOBS.c.company) == f.company.lower())
    if f.work_arrangement:
        stmt = stmt.where(_JOBS.c.work_arrangement.in_(f.work_arrangement))
    if f.country:
        stmt = stmt.where(
            or_(
                *(
                    or_(
                        literal(c).op("=")(func.any(_JOBS.c.country_restrictions)),
                        _JOBS.c.locations.contains([{"country_code": c}]),
                    )
                    for c in f.country
                )
            )
        )
    if f.seniority:
        stmt = stmt.where(func.lower(_JOBS.c.seniority) == f.seniority.lower())
    if f.has_salary is not None:
        has = or_(_JOBS.c.salary_min.is_not(None), _JOBS.c.salary_max.is_not(None))
        stmt = stmt.where(has if f.has_salary else ~has)
    if f.posted_within_days is not None:
        stmt = stmt.where(
            func.now() - func.make_interval(0, 0, 0, f.posted_within_days) <= SORT_KEY
        )
    if f.source:
        stmt = stmt.where(_SOURCES.c.key.in_(f.source))
    if f.state == "saved":
        stmt = stmt.where(_STATES.c.saved_at.is_not(None))
    elif f.state == "dismissed":
        stmt = stmt.where(_STATES.c.dismissed_at.is_not(None))
    elif f.state == "hidden_dismissed":
        # An owned anti-join, not ``WHERE states.dismissed_at IS NULL`` on the outer-joined row:
        # the planner misestimates that filter (~50 of 10k rows) and then seq-scans ``jobs`` and
        # sorts instead of walking ``ix_jobs_posted`` under the LIMIT (P1-T28 EXPLAIN test).
        # Same result: a job is hidden iff the caller has a state row with ``dismissed_at``.
        hidden = _STATES.alias("dismissed_states")  # not correlated to the outer join
        stmt = stmt.where(
            ~exists().where(
                owned_by(hidden.c.user_id, scope),
                hidden.c.job_id == _JOBS.c.id,
                hidden.c.dismissed_at.is_not(None),
            )
        )
    if not f.include_closed:
        stmt = stmt.where(~MAY_BE_CLOSED)
    return stmt


def search_posted(
    session: Session,
    scope: TenantScope,
    f: JobFilters,
    *,
    limit: int,
    after: tuple[datetime, uuid.UUID] | None,
) -> list[dict[str, Any]]:
    """Keyset page ordered by ``(coalesce(posted_at, fetched_at) DESC, id DESC)``."""
    stmt = _filtered(scope, f)
    if after is not None:
        stmt = stmt.where(tuple_(SORT_KEY, _JOBS.c.id) < tuple_(literal(after[0]), after[1]))
    stmt = stmt.order_by(SORT_KEY.desc(), _JOBS.c.id.desc()).limit(limit)
    return [dict(r) for r in session.execute(stmt).mappings()]


def count_filtered(session: Session, scope: TenantScope, f: JobFilters) -> int:
    sub = _filtered(scope, f).subquery()
    return int(session.execute(select(func.count()).select_from(sub)).scalar_one())


def get_visible_job(session: Session, scope: TenantScope, job_id: uuid.UUID) -> dict[str, Any]:
    row = (
        session.execute(
            _base(scope).add_columns(_JOBS.c.description_sanitized).where(_JOBS.c.id == job_id)
        )
        .mappings()
        .first()
    )
    if row is None:
        raise NotFound()
    return dict(row)


def require_visible(session: Session, scope: TenantScope, job_id: uuid.UUID) -> None:
    found = session.execute(
        select(_JOBS.c.id)
        .select_from(_JOBS.join(_SOURCES, _SOURCES.c.id == _JOBS.c.source_id))
        .where(_JOBS.c.id == job_id, _visible())
    ).first()
    if found is None:
        raise NotFound()


# --- job_user_states (C) -------------------------------------------------------------------------


def set_state(
    session: Session, scope: TenantScope, job_id: uuid.UUID, *, saved: bool, dismissed: bool
) -> None:
    """Saved and dismissed are mutually exclusive (CHECK); both false removes the row."""
    if not saved and not dismissed:
        session.execute(
            delete(_STATES).where(owned_by(_STATES.c.user_id, scope), _STATES.c.job_id == job_id)
        )
        return
    now = func.now()
    stmt = pg_insert(_STATES).values(
        user_id=scope.user_id,
        job_id=job_id,
        saved_at=now if saved else None,
        dismissed_at=now if dismissed else None,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[_STATES.c.user_id, _STATES.c.job_id],
        set_={
            # keep the original timestamp when the flag is already set
            "saved_at": func.coalesce(_STATES.c.saved_at, now) if saved else None,
            "dismissed_at": func.coalesce(_STATES.c.dismissed_at, now) if dismissed else None,
            "updated_at": now,
        },
        where=owned_by(_STATES.c.user_id, scope),
    )
    session.execute(stmt)


def get_state(
    session: Session, scope: TenantScope, job_id: uuid.UUID
) -> tuple[datetime | None, datetime | None]:
    """Scoped single-row read (cross-user matrix); NotFound when the caller has no row."""
    row = session.execute(
        select(_STATES.c.saved_at, _STATES.c.dismissed_at).where(
            owned_by(_STATES.c.user_id, scope), _STATES.c.job_id == job_id
        )
    ).first()
    if row is None:
        raise NotFound()
    return row[0], row[1]


def update_own_state(session: Session, scope: TenantScope, job_id: uuid.UUID) -> None:
    get_state(session, scope, job_id)
    set_state(session, scope, job_id, saved=True, dismissed=False)


def delete_own_state(session: Session, scope: TenantScope, job_id: uuid.UUID) -> None:
    get_state(session, scope, job_id)
    set_state(session, scope, job_id, saved=False, dismissed=False)


# --- job_reports (C) -----------------------------------------------------------------------------


def create_report(
    session: Session, scope: TenantScope, job_id: uuid.UUID, reason: str, note: str | None
) -> dict[str, Any]:
    """One open report per user/job (partial unique index) -> 409 CONFLICT."""
    # Review M3: per-user daily cap. Lock the caller's users row first so concurrent reports
    # of the same user serialize and the count cannot race.
    session.execute(
        select(_USERS.c.id).where(owned_by(_USERS.c.id, scope)).with_for_update()
    ).first()
    recent = session.execute(
        select(func.count())
        .select_from(_REPORTS)
        .where(
            owned_by(_REPORTS.c.user_id, scope),
            _REPORTS.c.created_at > func.now() - text("interval '24 hours'"),
        )
    ).scalar_one()
    if int(recent) >= REPORTS_PER_DAY:
        raise RateLimited(headers={"Retry-After": "3600"})
    report_id = uuid.uuid4()
    stmt = (
        _REPORTS.insert()
        .values(id=report_id, user_id=scope.user_id, job_id=job_id, reason=reason, note=note)
        .returning(
            _REPORTS.c.id,
            _REPORTS.c.job_id,
            _REPORTS.c.reason,
            _REPORTS.c.status,
            _REPORTS.c.created_at,
        )
    )
    try:
        row = session.execute(stmt).mappings().one()
    except IntegrityError as exc:  # the transaction is rolled back by the caller's unit
        raise Conflict() from exc
    return dict(row)


def get_report(session: Session, scope: TenantScope, report_id: uuid.UUID) -> uuid.UUID:
    found = session.execute(
        select(_REPORTS.c.id).where(owned_by(_REPORTS.c.user_id, scope), _REPORTS.c.id == report_id)
    ).first()
    if found is None:
        raise NotFound()
    return report_id


# --- match_results (C cache) and the profile revision ---------------------------------------------


def profile_revision(session: Session, scope: TenantScope) -> int:
    return int(
        session.execute(
            select(_USERS.c.profile_revision).where(owned_by(_USERS.c.id, scope))
        ).scalar_one()
    )


def cached_matches(
    session: Session, scope: TenantScope, job_ids: list[uuid.UUID], algo_version: str
) -> dict[uuid.UUID, dict[str, Any]]:
    if not job_ids:
        return {}
    rows = session.execute(
        select(_MATCHES).where(
            owned_by(_MATCHES.c.user_id, scope),
            _MATCHES.c.job_id.in_(job_ids),
            _MATCHES.c.algo_version == algo_version,
        )
    ).mappings()
    return {r["job_id"]: dict(r) for r in rows}


def store_match(
    session: Session,
    scope: TenantScope,
    job_id: uuid.UUID,
    *,
    algo_version: str,
    profile_revision: int,
    job_raw_hash: bytes,
    fit_score: Decimal | None,
    components: list[Any],
    eligibility: dict[str, Any],
) -> datetime:
    values = {
        "profile_revision": profile_revision,
        "job_raw_hash": job_raw_hash,
        "fit_score": fit_score,
        "components": components,
        "eligibility": eligibility,
        "computed_at": func.now(),
    }
    stmt = pg_insert(_MATCHES).values(
        user_id=scope.user_id, job_id=job_id, algo_version=algo_version, **values
    )
    upsert = stmt.on_conflict_do_update(
        index_elements=[_MATCHES.c.user_id, _MATCHES.c.job_id, _MATCHES.c.algo_version],
        set_=values,
        where=owned_by(_MATCHES.c.user_id, scope),
    ).returning(_MATCHES.c.computed_at)
    computed_at: datetime = session.execute(upsert).scalar_one()
    return computed_at


def store_matches(
    session: Session, scope: TenantScope, rows: list[dict[str, Any]]
) -> dict[uuid.UUID, datetime]:
    """One batched upsert for a page of computed matches (review M3 write amplification).
    Each dict holds job_id, algo_version, profile_revision, job_raw_hash, fit_score,
    components, eligibility."""
    if not rows:
        return {}
    stmt = pg_insert(_MATCHES).values(
        [{**r, "user_id": scope.user_id, "computed_at": func.now()} for r in rows]
    )
    cols = ("profile_revision", "job_raw_hash", "fit_score", "components", "eligibility")
    upsert = stmt.on_conflict_do_update(
        index_elements=[_MATCHES.c.user_id, _MATCHES.c.job_id, _MATCHES.c.algo_version],
        set_={**{c: stmt.excluded[c] for c in cols}, "computed_at": func.now()},
        where=owned_by(_MATCHES.c.user_id, scope),
    ).returning(_MATCHES.c.job_id, _MATCHES.c.computed_at)
    return {r[0]: r[1] for r in session.execute(upsert)}


def get_match_row(session: Session, scope: TenantScope, job_id: uuid.UUID) -> uuid.UUID:
    """Scoped single-row read of the caller's cache rows for one job (cross-user matrix)."""
    found = session.execute(
        select(_MATCHES.c.job_id).where(
            owned_by(_MATCHES.c.user_id, scope), _MATCHES.c.job_id == job_id
        )
    ).first()
    if found is None:
        raise NotFound()
    return job_id


def delete_own_match(session: Session, scope: TenantScope, job_id: uuid.UUID) -> None:
    get_match_row(session, scope, job_id)
    session.execute(
        delete(_MATCHES).where(owned_by(_MATCHES.c.user_id, scope), _MATCHES.c.job_id == job_id)
    )


# --- Export (P1-T21, FR-PRIV-1): the caller's own states and reports, match cache excluded ------


def export_states(session: Session, scope: TenantScope) -> list[dict[str, Any]]:
    rows = session.execute(
        select(
            JobUserState.job_id,
            JobUserState.saved_at,
            JobUserState.dismissed_at,
            JobUserState.updated_at,
        )
        .where(owned_by(JobUserState.user_id, scope))
        .order_by(JobUserState.updated_at, JobUserState.job_id)
    ).all()
    return [dict(r._mapping) for r in rows]


def export_reports(session: Session, scope: TenantScope) -> list[dict[str, Any]]:
    rows = session.execute(
        select(
            JobReport.id,
            JobReport.job_id,
            JobReport.reason,
            JobReport.note,
            JobReport.status,
            JobReport.created_at,
            JobReport.resolved_at,
        )
        .where(owned_by(JobReport.user_id, scope))
        .order_by(JobReport.created_at, JobReport.id)
    ).all()
    return [dict(r._mapping) for r in rows]
