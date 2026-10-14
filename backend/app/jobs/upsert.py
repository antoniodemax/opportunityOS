"""``upsert_normalized``: the one write path from a ``NormalizedJob`` to ``jobs`` (P1-T17).

Runs in the worker (role ``app_worker``) inside the ingestion transaction. Rules
(DATABASE_SCHEMA 5.3/5.4, INTEGRATIONS D):
- listing-host allowlist (N-4): the host of ``canonical_url`` and of a non-NULL ``apply_url``
  must be an exact member of the source's ``listing_hosts``; otherwise the item is quarantined
  with ``url_host_not_allowed`` (the trigger ``jobs_url_host_check`` is the backstop);
- a tombstoned ``(source_id, source_job_id)`` is never (re)created (pre-check here; the
  ``jobs_tombstone_guard`` trigger is authoritative and closes the race with a takedown);
- dedup: unique ``(source_id, source_job_id)``; an unchanged item (same ``raw_hash``) only
  advances ``last_seen_at`` and resets ``missed_refreshes``, so re-ingesting the same data is a
  no-op on content and ``updated_at``;
- ``storage_rule = metadata_only`` stores no description;
- never stored: raw description HTML, logo URLs, the raw provider item (only hashes).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal

from sqlalchemy import Table, and_, exists, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.jobs.models import Job, JobTombstone
from app.sources.adapter import NormalizedJob, QuarantineError, url_host

_JOBS: Final[Table] = Job.__table__  # type: ignore[assignment]
_TOMBSTONES: Final[Table] = JobTombstone.__table__  # type: ignore[assignment]

UpsertResult = Literal["inserted", "updated", "unchanged", "tombstoned"]
# SQLSTATE raised by the jobs_tombstone_guard trigger (migration 0008, review L-1).
TOMBSTONED_SQLSTATE: Final = "OS409"


@dataclass(frozen=True, slots=True)
class SourceRules:
    """The register fields ingestion needs (read once per pass)."""

    id: uuid.UUID
    listing_hosts: frozenset[str]
    storage_rule: str


def check_listing_hosts(job: NormalizedJob, rules: SourceRules) -> None:
    for url in (job.canonical_url, job.apply_url):
        if url is not None and url_host(url) not in rules.listing_hosts:
            raise QuarantineError("url_host_not_allowed")


def strip_nul(value: Any) -> Any:
    """Review H1: PostgreSQL text and jsonb refuse U+0000; drop it from every string, in
    nested lists/dicts too (defence in depth; the sanitizer already removes controls)."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [strip_nul(v) for v in value]
    if isinstance(value, dict):
        return {strip_nul(k): strip_nul(v) for k, v in value.items()}
    return value


def content_values(job: NormalizedJob, rules: SourceRules) -> dict[str, Any]:
    """Column values derived from the normalized item (no raw HTML, no logo)."""
    return {k: strip_nul(v) for k, v in _content_values(job, rules).items()}


def _content_values(job: NormalizedJob, rules: SourceRules) -> dict[str, Any]:
    store_description = rules.storage_rule == "full"
    return {
        "title": job.title,
        "company": job.company,
        "locations": [
            {"raw": loc.raw, **({"country_code": loc.country_code} if loc.country_code else {})}
            for loc in job.locations
        ],
        "work_arrangement": job.work_arrangement,
        "arrangement_evidence": {
            "field": job.arrangement_evidence.field,
            "span": job.arrangement_evidence.span,
            "rule": job.arrangement_evidence.rule,
        },
        "country_restrictions": job.country_restrictions or None,
        "employment_type": job.employment_type,
        "seniority": job.seniority,
        "salary_min": job.salary_min,
        "salary_max": job.salary_max,
        "salary_currency": job.salary_currency,
        "salary_period": job.salary_period,
        "description_sanitized": job.description_sanitized if store_description else None,
        "description_text": (job.description_text or None) if store_description else None,
        "canonical_url": job.canonical_url,
        "apply_url": job.apply_url,
        "sponsorship_status": job.sponsorship_status,
        "sponsorship_evidence_quote": job.sponsorship_evidence_quote,
        "sponsorship_evidence_url": job.sponsorship_evidence_url,
        "posted_at": job.posted_at,
        "expires_at": job.expires_at,
        "raw_hash": job.raw_hash,
        "raw_description_sha256": job.raw_description_sha256,
        "dedup_key": job.dedup_key,
    }


def upsert_normalized(
    session: Session, rules: SourceRules, job: NormalizedJob, *, now: datetime
) -> UpsertResult:
    """Insert, update or touch one job. Raises ``QuarantineError`` for an off-list host."""
    check_listing_hosts(job, rules)
    tombstoned = session.execute(
        select(
            exists().where(
                _TOMBSTONES.c.source_id == rules.id,
                _TOMBSTONES.c.source_job_id == job.source_job_id,
            )
        )
    ).scalar_one()
    if tombstoned:
        return "tombstoned"

    values = content_values(job, rules)
    inserted = session.execute(
        pg_insert(_JOBS)
        .values(
            id=uuid.uuid4(),
            source_id=rules.id,
            source_job_id=strip_nul(job.source_job_id),
            fetched_at=now,
            last_seen_at=now,
            **values,
        )
        .on_conflict_do_nothing(index_elements=[_JOBS.c.source_id, _JOBS.c.source_job_id])
        .returning(_JOBS.c.id)
    ).first()
    if inserted is not None:
        return "inserted"

    key = and_(
        _JOBS.c.source_id == rules.id,
        _JOBS.c.source_job_id == job.source_job_id,
        _JOBS.c.taken_down_at.is_(None),
    )
    changed = session.execute(
        update(_JOBS)
        .where(key, _JOBS.c.raw_hash != job.raw_hash)
        .values(
            **values,
            last_seen_at=now,
            missed_refreshes=0,
            closed_at=None,
            updated_at=now,
        )
        .returning(_JOBS.c.id)
    ).first()
    if changed is not None:
        return "updated"
    session.execute(
        update(_JOBS).where(key).values(last_seen_at=now, missed_refreshes=0, closed_at=None)
    )
    return "unchanged"


def mark_missed(session: Session, source_id: uuid.UUID, *, pass_started_at: datetime) -> int:
    """After a COMPLETE pass only: +1 ``missed_refreshes`` for jobs the pass did not see."""
    result = session.execute(
        update(_JOBS)
        .where(
            _JOBS.c.source_id == source_id,
            _JOBS.c.last_seen_at < pass_started_at,
            _JOBS.c.taken_down_at.is_(None),
        )
        .values(missed_refreshes=_JOBS.c.missed_refreshes + 1)
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


def status_candidates(
    session: Session, source_id: uuid.UUID, *, now: datetime, limit: int
) -> list[str]:
    """Jobs to check through the source status endpoint (FR-DISC-3.2): unseen for >= 8 days
    or missing from >= 2 consecutive full passes, not already closed or taken down."""
    from datetime import timedelta

    rows = session.execute(
        select(_JOBS.c.source_job_id)
        .where(
            _JOBS.c.source_id == source_id,
            _JOBS.c.closed_at.is_(None),
            _JOBS.c.taken_down_at.is_(None),
            (_JOBS.c.missed_refreshes >= 2) | (_JOBS.c.last_seen_at < now - timedelta(days=8)),
        )
        .order_by(_JOBS.c.status_checked_at.asc().nulls_first(), _JOBS.c.id)
        .limit(limit)
    ).all()
    return [str(r[0]) for r in rows]


def apply_statuses(
    session: Session, source_id: uuid.UUID, statuses: dict[str, str], *, now: datetime
) -> int:
    """Only an explicit ``closed`` closes a job; ``unknown`` leaves it unchanged."""
    closed = [i for i, s in statuses.items() if s == "closed"]
    session.execute(
        update(_JOBS)
        .where(_JOBS.c.source_id == source_id, _JOBS.c.source_job_id.in_(list(statuses)))
        .values(status_checked_at=now)
    )
    if not closed:
        return 0
    result = session.execute(
        update(_JOBS)
        .where(
            _JOBS.c.source_id == source_id,
            _JOBS.c.source_job_id.in_(closed),
            _JOBS.c.closed_at.is_(None),
        )
        .values(closed_at=now, updated_at=now)
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


def touch_seen(session: Session, source_id: uuid.UUID, ids: list[str], *, now: datetime) -> int:
    """Advance ``last_seen_at`` for existing jobs whose items were present but quarantined."""
    if not ids:
        return 0
    result = session.execute(
        update(_JOBS)
        .where(
            _JOBS.c.source_id == source_id,
            _JOBS.c.source_job_id.in_(ids),
            _JOBS.c.taken_down_at.is_(None),
        )
        .values(last_seen_at=now)
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]
