"""Worker side of account deletion (P1-T21; DATABASE_SCHEMA 6.3).

``delete_account`` (payload = request id only): call ``delete_user`` (purge_owner, EXECUTE
app_worker), which derives the user from the request and deletes every database row in one
transaction. ``not_eligible``/``rate_limited`` raise a JobError with that code, which the queue
retries with the fixed 1-hour backoff (``app.queue.backoff.FIXED_RETRY``) up to the 30 attempts
the database gives this job type. On ``completed`` the ledger entry is appended before the
transaction commits. Module ``delete_user_data`` hooks are for non-database artifacts only;
Phase 1 has none (no object storage yet), so nothing else runs here.

``check_deletion_sla`` runs on the worker's inline maintenance schedule (6.1): non-zero counts
emit the allow-listed WARNING ``deletion.sla_stale`` (counts only, no ids).
"""

from __future__ import annotations

import logging
import uuid
from typing import TYPE_CHECKING

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.platform.logging import log_event
from app.privacy.ledger import FileLedger, LedgerError
from app.queue.errors import JobError, PermanentJobError

if TYPE_CHECKING:
    from app.worker.handlers import JobContext

logger = logging.getLogger("app.worker")

DELETE_ACCOUNT = "delete_account"
_DELETE = text("SELECT outcome, principal_hash, completed_at FROM public.delete_user(:r)")
_STATE = text("SELECT public.deletion_request_state(:r)")
_CLOSED = frozenset({"cancelled", "completed"})
_SLA = text("SELECT queued_overdue, purging_stuck, failed FROM public.deletion_sla_status()")


class DeleteAccountHandler:
    def __init__(self, ledger: FileLedger | None) -> None:
        self._ledger = ledger

    def __call__(self, ctx: JobContext) -> None:
        try:
            request_id = uuid.UUID(str(ctx.job.payload.get("deletion_request_id")))
        except ValueError:
            raise PermanentJobError("bad payload", code="BAD_PAYLOAD") from None
        if self._ledger is None:
            raise JobError("no ledger", code="LEDGER_UNCONFIGURED")
        row = ctx.session.execute(_DELETE, {"r": request_id}).one()
        outcome, digest, completed_at = str(row[0]), row[1], row[2]
        if outcome == "not_eligible":
            # Review L-5 (T22A): a request the owner cancelled, or one already completed (e.g.
            # by a ledger replay), never becomes eligible; finish instead of retrying 30 times.
            state = ctx.session.execute(_STATE, {"r": request_id}).scalar_one_or_none()
            if state in _CLOSED:
                log_event(logger, logging.INFO, "deletion.request_closed", job_type=DELETE_ACCOUNT)
                return
            raise JobError("not eligible", code="NOT_ELIGIBLE")
        if outcome == "rate_limited":
            raise JobError("rate limited", code="RATE_LIMITED")
        if outcome != "completed" or digest is None or completed_at is None:
            raise JobError("unexpected outcome", code="UNEXPECTED_OUTCOME")
        try:
            self._ledger.append(bytes(digest), completed_at, request_id)  # DB time (L-3)
        except LedgerError:
            raise JobError("ledger", code="LEDGER_UNAVAILABLE") from None  # rolls the purge back
        log_event(logger, logging.INFO, "deletion.completed", job_type=DELETE_ACCOUNT)


def check_deletion_sla(session: Session) -> tuple[int, int, int]:
    queued_overdue, purging_stuck, failed = (int(v) for v in session.execute(_SLA).one())
    for code, count in (
        ("QUEUED_OVERDUE", queued_overdue),
        ("PURGING_STUCK", purging_stuck),
        ("FAILED", failed),
    ):
        if count:
            log_event(logger, logging.WARNING, "deletion.sla_stale", error_code=code, count=count)
    return queued_overdue, purging_stuck, failed
