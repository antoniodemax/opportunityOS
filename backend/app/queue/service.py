"""Postgres-backed job queue (ADR 0005; DATABASE_SCHEMA 6.1).

Every statement here is written to pass ``background_jobs_worker_guard``:

- enqueue (``app_api``): only the six granted columns; ``max_attempts`` comes from the
  ``background_jobs_defaults`` trigger, ``status``/``attempts`` from column defaults;
- claim (``app_worker``): ONE ``UPDATE ... WHERE id IN (SELECT ... FOR UPDATE SKIP LOCKED)
  RETURNING``; ``attempts + 1`` only while ``attempts < max_attempts``; lease <= 15 minutes;
  the guard stamps ``claimed_at``;
- renew: only ``locked_until`` changes, never past ``claimed_at + 2 hours``;
- retry (``running -> queued``): ``run_at`` forward by 1 s .. 1 h, attempts unchanged;
- finish (``running -> succeeded|dead``): ``finished_at`` set and ``sealed_secret`` NULL in the
  same statement (N-1);
- sweep: an expired lease at ``attempts = max_attempts`` goes ``dead`` (it can never be claimed).

Finish and retry are fenced on ``status = 'running' AND locked_by = :worker`` so a worker that
lost its lease changes nothing (handlers are at-least-once and must be idempotent).
"""

from __future__ import annotations

import json
import secrets
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast

from sqlalchemy import CursorResult, bindparam, text
from sqlalchemy.dialects.postgresql import BYTEA
from sqlalchemy.orm import Session

from app.queue.backoff import Uniform, retry_delay_seconds
from app.queue.errors import LeaseLost, PermanentJobError, format_last_error

MAX_LEASE_S = 15 * 60
DEFAULT_LEASE_S = 5 * 60
LEASE_EXPIRED_ERROR = "LeaseExpired:LEASE_EXPIRED"


@dataclass(frozen=True)
class ClaimedJob:
    id: uuid.UUID
    type: str
    payload: Mapping[str, Any]
    attempts: int
    max_attempts: int
    sealed_secret: bytes | None
    created_at: datetime


def _lease(seconds: float) -> float:
    if not 0 < seconds <= MAX_LEASE_S:
        raise ValueError("lease must be between 0 and 15 minutes (DATABASE_SCHEMA 6.1)")
    return float(seconds)


_INSERT = text(
    "INSERT INTO public.background_jobs (id, type, payload, sealed_secret, dedupe_key, run_at) "
    "VALUES (:id, :type, CAST(:payload AS jsonb), :sealed, :dedupe, COALESCE(:run_at, now())) "
    "ON CONFLICT (dedupe_key) WHERE status IN ('queued', 'running') DO NOTHING RETURNING id"
).bindparams(bindparam("sealed", type_=BYTEA))
_EXISTING = text(
    "SELECT id FROM public.background_jobs "
    "WHERE dedupe_key = :dedupe AND status IN ('queued', 'running')"
)


def enqueue(
    session: Session,
    job_type: str,
    payload: Mapping[str, Any],
    *,
    dedupe_key: str | None = None,
    run_at: datetime | None = None,
    job_id: uuid.UUID | None = None,
    sealed_secret: bytes | None = None,
) -> uuid.UUID:
    """Insert a job in the caller's transaction; idempotent on ``dedupe_key``.

    ``payload`` holds non-secret ids only (6.1). Returns the id of the new job, or of the live
    (``queued``/``running``) job that already holds ``dedupe_key``.
    """
    params = {
        "id": job_id or uuid.uuid4(),
        "type": job_type,
        "payload": json.dumps(dict(payload), separators=(",", ":"), sort_keys=True),
        "sealed": sealed_secret,
        "dedupe": dedupe_key,
        "run_at": run_at,
    }
    for _ in range(2):  # the live holder may finish between the two statements: insert again
        inserted = session.execute(_INSERT, params).scalar_one_or_none()
        if inserted is not None:
            return uuid.UUID(str(inserted))
        existing = session.execute(_EXISTING, {"dedupe": dedupe_key}).scalar_one_or_none()
        if existing is not None:
            return uuid.UUID(str(existing))
    raise RuntimeError("enqueue: dedupe_key contention")


_CLAIM = text(
    "UPDATE public.background_jobs SET status = 'running', locked_by = :worker, "
    "locked_until = now() + make_interval(secs => :lease), attempts = attempts + 1 "
    "WHERE id IN (SELECT id FROM public.background_jobs WHERE attempts < max_attempts AND "
    "((status = 'queued' AND run_at <= now()) OR (status = 'running' AND locked_until < now())) "
    "ORDER BY run_at LIMIT :n FOR UPDATE SKIP LOCKED) "
    "RETURNING id, type, payload, attempts, max_attempts, sealed_secret, created_at"
)


def claim(
    session: Session, worker_id: str, *, limit: int = 1, lease_seconds: float = DEFAULT_LEASE_S
) -> list[ClaimedJob]:
    """Claim up to ``limit`` due jobs (commit promptly so other workers skip them)."""
    lease = _lease(lease_seconds)
    rows = session.execute(_CLAIM, {"worker": worker_id, "lease": lease, "n": limit}).all()
    return [
        ClaimedJob(
            id=uuid.UUID(str(r.id)),
            type=r.type,
            payload=dict(r.payload),
            attempts=int(r.attempts),
            max_attempts=int(r.max_attempts),
            sealed_secret=None if r.sealed_secret is None else bytes(r.sealed_secret),
            created_at=r.created_at,
        )
        for r in rows
    ]


_RENEW = text(
    "UPDATE public.background_jobs SET locked_until = LEAST("
    "clock_timestamp() + make_interval(secs => :lease), claimed_at + interval '2 hours' "
    "- interval '1 second') "
    "WHERE id = :id AND status = 'running' AND locked_by = :worker "
    "AND locked_until >= clock_timestamp() "
    "AND clock_timestamp() < claimed_at + interval '2 hours' - interval '1 second' RETURNING id"
)


def renew_lease(session: Session, job: ClaimedJob, worker_id: str, *, lease_seconds: float) -> bool:
    """Extend this worker's lease; False when it no longer holds it or the 2-hour cap is near."""
    lease = _lease(lease_seconds)
    row = session.execute(_RENEW, {"id": job.id, "worker": worker_id, "lease": lease}).first()
    return row is not None


_COMPLETE = text(
    "UPDATE public.background_jobs SET status = 'succeeded', finished_at = clock_timestamp(), "
    "sealed_secret = NULL, locked_until = NULL "
    "WHERE id = :id AND status = 'running' AND locked_by = :worker RETURNING id"
)


def complete(session: Session, job: ClaimedJob, worker_id: str) -> None:
    """Mark succeeded in the handler's transaction; raises LeaseLost (caller rolls back)."""
    if session.execute(_COMPLETE, {"id": job.id, "worker": worker_id}).first() is None:
        raise LeaseLost("job is no longer held by this worker")


_DEAD = text(
    "UPDATE public.background_jobs SET status = 'dead', finished_at = clock_timestamp(), "
    "sealed_secret = NULL, last_error = :error "
    "WHERE id = :id AND status = 'running' AND locked_by = :worker RETURNING id"
)
_RETRY = text(
    "UPDATE public.background_jobs SET status = 'queued', locked_by = NULL, locked_until = NULL, "
    "run_at = clock_timestamp() + make_interval(secs => :delay), last_error = :error "
    "WHERE id = :id AND status = 'running' AND locked_by = :worker RETURNING id"
)


_RNG = secrets.SystemRandom()


def fail(
    session: Session,
    job: ClaimedJob,
    worker_id: str,
    exc: BaseException,
    *,
    rng: Uniform = _RNG.uniform,
) -> Literal["queued", "dead", "lease_lost"]:
    """Record a failed attempt: retry with backoff, or dead-letter (secret nulled)."""
    error = format_last_error(exc)
    if isinstance(exc, PermanentJobError) or job.attempts >= job.max_attempts:
        row = session.execute(_DEAD, {"id": job.id, "worker": worker_id, "error": error}).first()
        return "dead" if row is not None else "lease_lost"
    code = error.split(":", 1)[1]
    delay = retry_delay_seconds(job.type, job.attempts, code, rng)
    row = session.execute(
        _RETRY, {"id": job.id, "worker": worker_id, "error": error, "delay": delay}
    ).first()
    return "queued" if row is not None else "lease_lost"


_SWEEP = text(
    "UPDATE public.background_jobs SET status = 'dead', finished_at = clock_timestamp(), "
    "sealed_secret = NULL, last_error = :error "
    "WHERE status = 'running' AND locked_until < now() AND attempts >= max_attempts"
)


def sweep_expired(session: Session) -> int:
    """Dead-letter running jobs whose lease expired on their last allowed attempt."""
    result = cast(CursorResult[Any], session.execute(_SWEEP, {"error": LEASE_EXPIRED_ERROR}))
    return int(result.rowcount or 0)
