"""Job handler registry (P1-T07; ADR 0005).

A handler receives a ``JobContext`` and does its work in ``ctx.session``, the transaction the
worker commits together with the ``succeeded`` transition; it must not commit itself, must be
idempotent (delivery is at-least-once) and raises ``JobError`` with a stable code on failure.
Later tasks add ``send_email`` (P1-T09), ``delete_account`` (P1-T21) and ingestion (P1-T17).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.platform.logging import log_event
from app.queue.service import ClaimedJob

logger = logging.getLogger("app.worker")


@dataclass(frozen=True)
class JobContext:
    session: Session
    job: ClaimedJob
    worker_id: str


Handler = Callable[[JobContext], None]


@dataclass(frozen=True)
class RetentionCounts:
    background_jobs: int
    auth_failure_events: int
    source_runs: int


def run_retention_purge(session: Session) -> RetentionCounts:
    """Definer ``retention_purge()`` (owner purge_owner, EXECUTE app_worker only; 6.1, M-3)."""
    row = session.execute(text("SELECT * FROM public.retention_purge()")).one()
    return RetentionCounts(int(row[0]), int(row[1]), int(row[2]))


def purge_expired(ctx: JobContext) -> None:
    """Retention purge. P1-T10 adds ``purge_expired_auth`` and ``rate_limit_purge``; P1-T21 the
    ``deletion_sla_status`` check (each a worker-executable definer)."""
    counts = run_retention_purge(ctx.session)
    log_event(
        logger,
        logging.INFO,
        "worker.retention_purged",
        job_type="purge_expired",
        count=counts.background_jobs + counts.auth_failure_events + counts.source_runs,
    )


HANDLERS: Mapping[str, Handler] = {
    "purge_expired": purge_expired,
}
