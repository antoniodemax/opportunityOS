"""Job handler registry (P1-T07; ADR 0005).

A handler receives a ``JobContext`` and does its work in ``ctx.session``, the transaction the
worker commits together with the ``succeeded`` transition; it must not commit itself, must be
idempotent (delivery is at-least-once) and raises ``JobError`` with a stable code on failure.
Handlers: ``purge_expired``, ``send_email`` (P1-T09), ``delete_account`` (P1-T21).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.email.port import EmailSender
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


def run_auth_purge(session: Session) -> int:
    """Definer ``purge_expired_auth()`` (identity_owner, EXECUTE app_worker; P1-T10 item 6)."""
    row = session.execute(text("SELECT * FROM public.purge_expired_auth()")).one()
    return int(row[0]) + int(row[1]) + int(row[2])


def run_rate_limit_purge(session: Session) -> int:
    """Definer ``rate_limit_purge()`` (limiter_owner, EXECUTE app_worker; 3.5)."""
    return int(session.execute(text("SELECT public.rate_limit_purge()")).scalar_one())


def purge_expired(ctx: JobContext) -> None:
    """Manual (owner-CLI-enqueued) run of the same maintenance the loop runs inline, including
    the ``deletion_sla_status`` check (P1-T21)."""
    from app.privacy.worker import check_deletion_sla

    check_deletion_sla(ctx.session)
    counts = run_retention_purge(ctx.session)
    auth = run_auth_purge(ctx.session)
    limits = run_rate_limit_purge(ctx.session)
    log_event(
        logger,
        logging.INFO,
        "worker.retention_purged",
        job_type="purge_expired",
        count=counts.background_jobs
        + counts.auth_failure_events
        + counts.source_runs
        + auth
        + limits,
    )


HANDLERS: Mapping[str, Handler] = {
    "purge_expired": purge_expired,
}


def build_handlers(
    *,
    private_key: str,
    sender: EmailSender,
    base_url: str,
    ledger_path: Path | None = None,
) -> Mapping[str, Handler]:
    """The worker's handler table with the configured email sender (P1-T09) and the deletion
    ledger (P1-T21; without a ledger ``delete_account`` retries and never purges)."""
    from app.privacy.ledger import FileLedger
    from app.privacy.worker import DELETE_ACCOUNT, DeleteAccountHandler
    from app.worker.send_email import SendEmailHandler

    return {
        **HANDLERS,
        "send_email": SendEmailHandler(private_key, sender, base_url),
        DELETE_ACCOUNT: DeleteAccountHandler(
            None if ledger_path is None else FileLedger(ledger_path)
        ),
    }
