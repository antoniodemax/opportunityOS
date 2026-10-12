"""The worker loop: claim, run, finish; poll; periodic maintenance (ADR 0005; NFR-REL-3).

Transactions (each one explicit, ``app.platform.db.transaction``):
1. claim a batch and COMMIT at once, so other workers skip those rows (SKIP LOCKED + lease);
2. per job: the handler's work and the ``succeeded`` transition commit TOGETHER; if this worker
   lost its lease meanwhile, ``complete`` raises ``LeaseLost`` and the work rolls back;
3. on a handler error: roll back, then record retry or dead-letter in a fresh transaction.

Shutdown: ``stop()`` (SIGTERM/SIGINT in ``__main__``) lets the current job finish, then exits.
Logs are allow-listed events only: job type, counts, exception class and stable code.
"""

from __future__ import annotations

import logging
import os
import secrets
import socket
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.platform.clock import Clock, SystemClock
from app.platform.db import transaction
from app.platform.logging import log_event
from app.queue.backoff import Uniform
from app.queue.errors import LeaseLost, UnknownJobType, format_last_error
from app.queue.service import (
    DEFAULT_LEASE_S,
    ClaimedJob,
    claim,
    complete,
    fail,
    sweep_expired,
)
from app.worker.handlers import (
    Handler,
    JobContext,
    run_auth_purge,
    run_rate_limit_purge,
    run_retention_purge,
)

logger = logging.getLogger("app.worker")

WORKER_ROLE = "app_worker"
MAINTENANCE_INTERVAL_S = 3600.0
_RNG = secrets.SystemRandom()


@dataclass(frozen=True)
class ScheduledTask:
    """Inline scheduled work (DATABASE_SCHEMA 6.1 "Scheduled maintenance"): the worker cannot
    enqueue its own jobs, so periodic tasks such as ingestion (P1-T17) run in the loop. The
    task owns its transactions and must be idempotent and restart-safe."""

    name: str
    interval_s: float
    run: Callable[[], object]


def default_worker_id() -> str:
    host = socket.gethostname()[:40] or "host"
    return f"{host}:{os.getpid()}:{secrets.token_hex(4)}"


class Worker:
    def __init__(
        self,
        factory: sessionmaker[Session],
        handlers: Mapping[str, Handler],
        *,
        worker_id: str | None = None,
        batch_size: int = 5,
        lease_seconds: float = DEFAULT_LEASE_S,
        poll_interval: float = 1.0,
        maintenance_interval: float | None = MAINTENANCE_INTERVAL_S,
        heartbeat: Path | None = None,
        clock: Clock | None = None,
        rng: Uniform = _RNG.uniform,
        scheduled: Sequence[ScheduledTask] = (),
    ) -> None:
        self.factory = factory
        self.handlers = handlers
        self.worker_id = worker_id or default_worker_id()
        self.batch_size = batch_size
        self.lease_seconds = lease_seconds
        self.poll_interval = poll_interval
        self.maintenance_interval = maintenance_interval
        self.heartbeat = heartbeat
        self.clock = clock or SystemClock()
        self.rng = rng
        self._stop = threading.Event()
        self._last_maintenance: float | None = None
        self.scheduled = tuple(scheduled)
        self._last_scheduled: dict[str, float] = {}

    # --- control ------------------------------------------------------------------------------

    def stop(self) -> None:
        self._stop.set()

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    def check_role(self) -> None:
        """Refuse to run as anything but app_worker (the guard and grants assume it)."""
        with transaction(self.factory) as session:
            role = session.execute(text("SELECT current_user")).scalar_one()
        if role != WORKER_ROLE:
            raise RuntimeError(f"the worker must connect as {WORKER_ROLE}")

    # --- one job --------------------------------------------------------------------------------

    def process(self, job: ClaimedJob) -> str:
        handler = self.handlers.get(job.type)
        try:
            with transaction(self.factory) as session:
                if handler is None:
                    raise UnknownJobType()
                handler(JobContext(session=session, job=job, worker_id=self.worker_id))
                complete(session, job, self.worker_id)
        except LeaseLost:
            log_event(logger, logging.WARNING, "worker.lease_lost", job_type=job.type)
            return "lease_lost"
        except Exception as exc:  # handler errors are data: record class + code, never text
            with transaction(self.factory) as session:
                outcome = fail(session, job, self.worker_id, exc, rng=self.rng)
            event = {"queued": "worker.job_retry", "dead": "worker.job_dead"}.get(
                outcome, "worker.lease_lost"
            )
            level = logging.ERROR if outcome == "dead" else logging.WARNING
            log_event(
                logger,
                level,
                event,
                job_type=job.type,
                error_class=type(exc).__name__,
                error_code=format_last_error(exc).split(":", 1)[1],
            )
            return outcome
        log_event(logger, logging.INFO, "worker.job_succeeded", job_type=job.type)
        return "succeeded"

    # --- loop -------------------------------------------------------------------------------------

    def maintenance_due(self) -> bool:
        if self.maintenance_interval is None:
            return False
        now = self.clock.monotonic()
        return self._last_maintenance is None or (
            now - self._last_maintenance >= self.maintenance_interval
        )

    def maintenance(self) -> None:
        """Periodic retention (DATABASE_SCHEMA 6.1): the worker has no INSERT on the queue, so
        it cannot enqueue its own ``purge_expired`` jobs; it calls the definer directly."""
        self._last_maintenance = self.clock.monotonic()
        with transaction(self.factory) as session:
            counts = run_retention_purge(session)
        log_event(
            logger,
            logging.INFO,
            "worker.retention_purged",
            count=counts.background_jobs + counts.auth_failure_events + counts.source_runs,
        )
        # P1-T10 item 6: each maintenance call in its own transaction.
        with transaction(self.factory) as session:
            auth = run_auth_purge(session)
        log_event(logger, logging.INFO, "worker.auth_purged", count=auth)
        with transaction(self.factory) as session:
            limits = run_rate_limit_purge(session)
        log_event(logger, logging.INFO, "worker.rate_limits_purged", count=limits)
        # P1-T21 (M-3): stale-deletion SLA monitor, counts only; WARNING when non-zero.
        from app.privacy.worker import check_deletion_sla

        with transaction(self.factory) as session:
            check_deletion_sla(session)

    def run_scheduled(self) -> None:
        """Run every due scheduled task; a failing task is logged (class only) and retried at
        its next interval, never stopping the loop or the other tasks."""
        for task in self.scheduled:
            now = self.clock.monotonic()
            last = self._last_scheduled.get(task.name)
            if last is not None and now - last < task.interval_s:
                continue
            self._last_scheduled[task.name] = now
            try:
                task.run()
            except Exception as exc:
                log_event(
                    logger, logging.ERROR, "worker.scheduled_failed", job_type=task.name, exc=exc
                )

    def beat(self) -> None:
        """Touch the heartbeat file (also called by long scheduled tasks, review M4)."""
        self._beat()

    def _beat(self) -> None:
        if self.heartbeat is not None:
            self.heartbeat.write_text(str(self.clock.time_ms()), encoding="ascii")

    def tick(self) -> int:
        """Sweep, claim one batch and run it. Returns the number of jobs processed."""
        if self.maintenance_due():
            self.maintenance()
        self.run_scheduled()
        with transaction(self.factory) as session:
            swept = sweep_expired(session)
        if swept:
            log_event(logger, logging.WARNING, "worker.lease_expired_dead", count=swept)
        with transaction(self.factory) as session:
            jobs = claim(
                session, self.worker_id, limit=self.batch_size, lease_seconds=self.lease_seconds
            )
        for job in jobs:
            self.process(job)
        self._beat()
        return len(jobs)

    def run_once(self) -> int:
        """Drain: process due jobs until none is left (or stop()), then return the count."""
        total = 0
        while not self.stopping:
            processed = self.tick()
            total += processed
            if processed == 0:
                break
        log_event(logger, logging.INFO, "worker.drained", count=total)
        return total

    def run_forever(self) -> None:
        log_event(logger, logging.INFO, "worker.started")
        while not self.stopping:
            try:
                processed = self.tick()
            except Exception as exc:  # database blips: log class only, back off, keep going
                log_event(logger, logging.ERROR, "worker.tick_failed", exc=exc)
                processed = 0
            if processed == 0:
                self._stop.wait(self.poll_interval)
        log_event(logger, logging.INFO, "worker.stopped")
