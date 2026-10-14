"""Ingestion pipeline (P1-T17; FR-SRC-3..5, FR-DISC-1..3, NFR-REL-3, NFR-OPS-3).

Runs INLINE on the worker's schedule (``app_worker`` has no INSERT on ``background_jobs``,
ADR 0005 amended): ``Ingestor.run_due()`` is called every ``INGEST_CHECK_INTERVAL_S`` by the
worker loop and ingests every enabled source whose ``next_run_at`` is due.

One pass, restart-safe by construction:
1. claim (own transaction, committed): lease the source row by moving ``next_run_at`` forward
   (``UPDATE ... WHERE next_run_at <= now`` so two workers cannot both win), mark any earlier
   ``running`` run of this source ``failed`` (``WorkerRestart:RUN_ABANDONED``, a killed pass),
   honour the register/adapter minimum interval, insert a ``running`` run and persist
   ``last_pass_at`` (start of this ATTEMPTED pass, any outcome).
2. fetch (no transaction): the adapter's bounded pass through the injected HTTP client.
3. store (one transaction): normalize + upsert every item, lifecycle bookkeeping, finish the
   run, update source health. A kill here rolls the whole pass back; the next pass after the
   lease re-does it, and the upsert is idempotent, so no duplicate and no half state exists.
4. status sync (own transactions): jobs missing from 2 full passes or unseen 8 days are checked
   through the adapter's status endpoint (<= 100 ids, ``last_status_at`` + 1 h minimum).

``PassResult.items`` hold raw provider HTML: they are only handed to ``normalize()`` and are
never persisted, logged or cached. Logs are allow-listed events with counts and codes only.
"""

from __future__ import annotations

import contextlib
import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Protocol

from sqlalchemy import Table, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from app.jobs.models import Source, SourceRun
from app.jobs.savepoint import savepoint
from app.jobs.upsert import (
    TOMBSTONED_SQLSTATE,
    SourceRules,
    apply_statuses,
    mark_missed,
    status_candidates,
    touch_seen,
    upsert_normalized,
)
from app.platform.db import transaction
from app.platform.logging import log_event
from app.sources.adapter import HttpGetter, NormalizedJob, PassResult, QuarantineError
from app.sources.jobicy import JobicyAdapter, StatusResult

logger = logging.getLogger("app.worker")

_SOURCES: Final[Table] = Source.__table__  # type: ignore[assignment]
_RUNS: Final[Table] = SourceRun.__table__  # type: ignore[assignment]

INGEST_CHECK_INTERVAL_S: Final = 60.0
LEASE: Final = timedelta(minutes=15)
STATUS_INTERVAL: Final = timedelta(hours=1)
STATUS_BATCH: Final = 100
MAX_FAILURES_RECORDED: Final = 1000
FAILURE_BACKOFF_CAP: Final = timedelta(hours=6)
ABANDONED: Final = "WorkerRestart:RUN_ABANDONED"
KILLED: Final = "SourceDisabled:KILL_SWITCH"
HEARTBEAT_EVERY: Final = 100
QUARANTINE_THRESHOLD: Final = 0.5  # more than half the fetched items quarantined -> partial
QUARANTINE_CODE: Final = "QUARANTINE_THRESHOLD"
_ID_SAFE = frozenset("0123456789")


class Adapter(Protocol):
    key: str

    def fetch(
        self,
        http: HttpGetter,
        *,
        now: datetime,
        last_pass_at: datetime | None,
        consecutive_deferrals: int = 0,
        on_page: Callable[[], None] | None = None,
    ) -> PassResult: ...

    def normalize(self, item: Mapping[str, Any], *, fetched_at: datetime) -> NormalizedJob: ...

    def check_status(
        self,
        http: HttpGetter,
        ids: list[str],
        *,
        now: datetime,
        last_status_at: datetime | None,
    ) -> StatusResult: ...


ADAPTERS: Final[Mapping[str, Callable[[], Adapter]]] = {"jobicy": JobicyAdapter}

HttpFactory = Callable[[str, frozenset[str]], HttpGetter]
"""(adapter_key, allowed_hosts) -> the SSRF-safe client bound to the register allowlist."""


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class PassReport:
    source_key: str
    run_id: uuid.UUID | None
    status: str  # success | partial | failed | skipped
    outcome: str
    fetched: int = 0
    upserted: int = 0
    unchanged: int = 0
    quarantined: int = 0
    closed: int = 0


@dataclass(frozen=True, slots=True)
class _Claim:
    source_id: uuid.UUID
    key: str
    adapter_key: str
    allowed_hosts: frozenset[str]
    rules: SourceRules
    previous_pass_at: datetime | None
    last_status_at: datetime | None
    consecutive_deferrals: int
    consecutive_failures: int
    run_id: uuid.UUID
    started_at: datetime


def _item_ref(item: object, index: int) -> str:
    """A safe identifier for the failure list: the numeric provider id or the position."""
    raw = item.get("id") if isinstance(item, Mapping) else None
    text = str(raw) if isinstance(raw, int | str) and not isinstance(raw, bool) else ""
    if 0 < len(text) <= 20 and set(text) <= _ID_SAFE:
        return text
    return f"#{index}"


class Ingestor:
    def __init__(
        self,
        factory: sessionmaker[Session],
        http_factory: HttpFactory,
        *,
        clock: Callable[[], datetime] = utcnow,
        adapters: Mapping[str, Callable[[], Adapter]] = ADAPTERS,
        heartbeat: Callable[[], None] | None = None,
    ) -> None:
        self.heartbeat = heartbeat  # review M4: beaten between pages and every N items
        self.factory = factory
        self.http_factory = http_factory
        self.clock = clock
        self.adapters = adapters

    # --- scheduling -------------------------------------------------------------------------

    def run_due(self) -> list[PassReport]:
        """Every enabled source whose ``next_run_at`` is due (the worker's inline schedule)."""
        now = self.clock()
        with transaction(self.factory) as session:
            keys = [
                str(k)
                for k in session.execute(
                    select(_SOURCES.c.key)
                    .where(
                        _SOURCES.c.enabled.is_(True),
                        (_SOURCES.c.next_run_at.is_(None)) | (_SOURCES.c.next_run_at <= now),
                    )
                    .order_by(_SOURCES.c.key)
                ).scalars()
            ]
        reports = []
        for key in keys:
            try:  # review H1: one source's crash never stops the others
                report = self.run_source(key)
            except Exception as exc:
                log_event(
                    logger, logging.ERROR, "ingest.source_crashed", job_type="ingest_source",
                    exc=exc,
                )  # fmt: skip
                continue
            if report is not None:
                reports.append(report)
        return reports

    # --- one pass ----------------------------------------------------------------------------

    def run_source(self, key: str) -> PassReport | None:
        adapter_key, claim = self._claim(key)
        if claim is None:
            return None if adapter_key is None else PassReport(key, None, "skipped", adapter_key)
        adapter = self.adapters[claim.adapter_key]()
        http = self.http_factory(claim.adapter_key, claim.allowed_hosts)
        try:
            result = adapter.fetch(
                http,
                now=claim.started_at,
                last_pass_at=claim.previous_pass_at,
                consecutive_deferrals=claim.consecutive_deferrals,
                on_page=self._beat,
            )
        except Exception as exc:  # adapters report errors; this is a bug or a transport crash
            result = PassResult("failed", error=type(exc).__name__)
        if not self._enabled(claim.source_id):  # review L2: kill switch flipped mid-pass
            result = PassResult("failed", error=KILLED)
        try:
            report = self._store(adapter, claim, result)
        except Exception as exc:  # review H1: an unexpected store error is a failed run
            report = self._record_crash(claim, exc)
        log_event(
            logger,
            logging.INFO if report.status == "success" else logging.WARNING,
            "ingest.pass_finished",
            job_type="ingest_source",
            status=report.status,
            error_code=report.outcome,
            count=report.upserted,
        )
        if report.status in ("success", "partial") and self._enabled(claim.source_id):
            closed = self._status_sync(adapter, claim, http)
            if closed:
                report = PassReport(**{**_asdict(report), "closed": closed})
        return report

    def _claim(self, key: str) -> tuple[str | None, _Claim | None]:
        now = self.clock()
        with transaction(self.factory) as session:
            row = (
                session.execute(
                    update(_SOURCES)
                    .where(
                        _SOURCES.c.key == key,
                        _SOURCES.c.enabled.is_(True),
                        (_SOURCES.c.next_run_at.is_(None)) | (_SOURCES.c.next_run_at <= now),
                    )
                    .values(next_run_at=now + LEASE)
                    .returning(*_SOURCES.c)
                )
                .mappings()
                .first()
            )
            if row is None:
                return None, None  # disabled (kill switch), unknown or leased elsewhere
            if row["adapter_key"] not in self.adapters:
                session.execute(
                    update(_SOURCES)
                    .where(_SOURCES.c.id == row["id"])
                    .values(next_run_at=now + FAILURE_BACKOFF_CAP, last_error_at=now)
                )
                return "adapter_missing", None
            per_hour = max(int(row["rate_limit_per_hour"]), 1)
            interval = timedelta(seconds=max(int(row["min_interval_seconds"]), 3600 // per_hour))
            last = row["last_pass_at"]
            if last is not None and now - last < interval:
                session.execute(
                    update(_SOURCES)
                    .where(_SOURCES.c.id == row["id"])
                    .values(next_run_at=last + interval)
                )
                return "rate_limited", None
            # Review L1: only runs older than the lease can belong to a dead worker.
            session.execute(
                update(_RUNS)
                .where(
                    _RUNS.c.source_id == row["id"],
                    _RUNS.c.status == "running",
                    _RUNS.c.started_at < now - LEASE,
                )
                .values(status="failed", finished_at=now, error_summary=ABANDONED)
            )
            run_id = uuid.uuid4()
            session.execute(
                _RUNS.insert().values(
                    id=run_id, source_id=row["id"], started_at=now, status="running"
                )
            )
            session.execute(
                update(_SOURCES).where(_SOURCES.c.id == row["id"]).values(last_pass_at=now)
            )
        return row["adapter_key"], _Claim(
            source_id=row["id"],
            key=row["key"],
            adapter_key=row["adapter_key"],
            allowed_hosts=frozenset(row["allowed_hosts"]),
            rules=SourceRules(row["id"], frozenset(row["listing_hosts"]), row["storage_rule"]),
            previous_pass_at=last,
            last_status_at=row["last_status_at"],
            consecutive_deferrals=int(row["consecutive_deferrals"]),
            consecutive_failures=int(row["consecutive_failures"]),
            run_id=run_id,
            started_at=now,
        )

    def _store(self, adapter: Adapter, claim: _Claim, result: PassResult) -> PassReport:
        now = claim.started_at
        interval = timedelta(hours=1)
        upserted = unchanged = quarantined = 0
        failures: list[dict[str, str]] = []
        quarantined_ids: list[str] = []
        fetched = len(result.items)
        error = result.error
        with transaction(self.factory) as session:
            if result.outcome in ("complete", "partial"):
                for index, item in enumerate(result.items):
                    if index % HEARTBEAT_EVERY == 0:
                        self._beat()
                    try:
                        job = adapter.normalize(item, fetched_at=now)
                    except QuarantineError as exc:
                        outcome, reason = None, exc.reason
                    except Exception:  # review H1: an adapter bug quarantines one item
                        outcome, reason = None, "normalize_error"
                    else:
                        outcome, reason = self._upsert(session, claim, job, now)
                    if outcome is None:
                        quarantined += 1
                    else:
                        if outcome == "tombstoned":
                            quarantined += 1
                            reason = "tombstoned"
                        else:
                            if outcome == "unchanged":
                                unchanged += 1
                            else:
                                upserted += 1
                            continue
                    ref = _item_ref(item, index)
                    if not ref.startswith("#"):
                        quarantined_ids.append(ref)
                    if len(failures) < MAX_FAILURES_RECORDED:
                        failures.append({"item": ref, "reason": reason})
            degraded = fetched > 0 and quarantined / fetched > QUARANTINE_THRESHOLD
            if degraded:
                # Re-review: a mostly-quarantined pass says nothing reliable about which jobs
                # left the feed. Never age jobs toward "may be closed" on it; the quarantined
                # ids that already exist WERE in the feed, so they count as seen.
                touch_seen(session, claim.source_id, quarantined_ids, now=now)
                error = QUARANTINE_CODE
            elif result.outcome == "complete":
                mark_missed(session, claim.source_id, pass_started_at=now)

            status, source_values = self._health(claim, result, now, interval)
            if degraded:
                status, source_values = "partial", self._degraded_values(claim, now)
            session.execute(
                update(_RUNS)
                .where(_RUNS.c.id == claim.run_id)
                .values(
                    status=status,
                    outcome=result.outcome,
                    finished_at=self.clock(),
                    items_fetched=fetched,
                    items_upserted=upserted,
                    items_unchanged=unchanged,
                    items_quarantined=quarantined,
                    error_summary=None if error is None else error[:200],
                    failures=failures,
                )
            )
            session.execute(
                update(_SOURCES).where(_SOURCES.c.id == claim.source_id).values(**source_values)
            )
        return PassReport(
            claim.key, claim.run_id, status, result.outcome, fetched, upserted, unchanged,
            quarantined,
        )  # fmt: skip

    @staticmethod
    def _upsert(
        session: Session, claim: _Claim, job: NormalizedJob, now: datetime
    ) -> tuple[str | None, str]:
        """One item in its own SAVEPOINT (review H1): a database rejection (NUL byte, CHECK,
        trigger) rolls back only this item, which is quarantined as ``db_rejected``."""
        try:
            with savepoint(session):
                return upsert_normalized(session, claim.rules, job, now=now), ""
        except QuarantineError as exc:
            return None, exc.reason
        except DBAPIError as exc:
            # Review L-1 (T22A): a takedown that committed between the tombstone pre-check and
            # the INSERT is refused by the jobs_tombstone_guard trigger; that is "tombstoned".
            if getattr(exc.orig, "sqlstate", None) == TOMBSTONED_SQLSTATE:
                return "tombstoned", ""
            return None, "db_rejected"
        except (ValueError, TypeError):
            return None, "db_rejected"

    @staticmethod
    def _degraded_values(claim: _Claim, now: datetime) -> dict[str, Any]:
        """Health degraded and backoff applied, exactly like a failed pass; no success."""
        failures = claim.consecutive_failures + 1
        backoff = min(timedelta(hours=1) * (2 ** min(failures - 1, 8)), FAILURE_BACKOFF_CAP)
        return {
            "last_error_at": now,
            "consecutive_failures": failures,
            "next_run_at": now + backoff,
        }

    def _enabled(self, source_id: uuid.UUID) -> bool:
        with transaction(self.factory) as session:
            return bool(
                session.execute(
                    select(_SOURCES.c.enabled).where(_SOURCES.c.id == source_id)
                ).scalar_one_or_none()
            )

    def _record_crash(self, claim: _Claim, exc: Exception) -> PassReport:
        """The store transaction failed as a whole: record a failed run, count the failure
        (health degraded, backoff applies). Class name and a fixed code only."""
        now = self.clock()
        failures = claim.consecutive_failures + 1
        backoff = min(timedelta(hours=1) * (2 ** min(failures - 1, 8)), FAILURE_BACKOFF_CAP)
        with transaction(self.factory) as session:
            session.execute(
                update(_RUNS)
                .where(_RUNS.c.id == claim.run_id)
                .values(
                    status="failed",
                    finished_at=now,
                    error_summary=f"{type(exc).__name__}:STORE_FAILED"[:200],
                )
            )
            session.execute(
                update(_SOURCES)
                .where(_SOURCES.c.id == claim.source_id)
                .values(last_error_at=now, consecutive_failures=failures, next_run_at=now + backoff)
            )
        return PassReport(claim.key, claim.run_id, "failed", "store_failed")

    def _beat(self) -> None:
        if self.heartbeat is not None:
            with contextlib.suppress(Exception):  # a heartbeat problem never fails the pass
                self.heartbeat()

    @staticmethod
    def _health(
        claim: _Claim, result: PassResult, now: datetime, interval: timedelta
    ) -> tuple[str, dict[str, Any]]:
        if result.outcome == "complete":
            return "success", {
                "last_success_at": now,
                "consecutive_failures": 0,
                "consecutive_deferrals": 0,
                "next_run_at": now + interval,
            }
        if result.outcome == "partial":
            return "partial", {
                "last_success_at": now,
                "consecutive_failures": 0,
                "consecutive_deferrals": 0,
                "next_run_at": now + interval,
            }
        if result.outcome == "rate_limited":
            wait = timedelta(seconds=result.retry_after_s or interval.total_seconds())
            return "failed", {"next_run_at": now + wait}
        if result.outcome == "deferred":
            wait = timedelta(seconds=result.retry_after_s or interval.total_seconds())
            return "failed", {
                "last_error_at": now,
                "consecutive_deferrals": claim.consecutive_deferrals + 1,
                "next_run_at": now + max(wait, interval),
            }
        failures = claim.consecutive_failures + 1
        backoff = min(interval * (2 ** min(failures - 1, 8)), FAILURE_BACKOFF_CAP)
        return "failed", {
            "last_error_at": now,
            "consecutive_failures": failures,
            "next_run_at": now + backoff,
        }

    def _status_sync(self, adapter: Adapter, claim: _Claim, http: HttpGetter) -> int:
        now = self.clock()
        check = getattr(adapter, "check_status", None)
        if check is None:
            return 0
        if claim.last_status_at is not None and now - claim.last_status_at < STATUS_INTERVAL:
            return 0
        with transaction(self.factory) as session:
            ids = status_candidates(session, claim.source_id, now=now, limit=STATUS_BATCH)
            if not ids:
                return 0
            session.execute(
                update(_SOURCES).where(_SOURCES.c.id == claim.source_id).values(last_status_at=now)
            )
        try:
            result: StatusResult = check(http, ids, now=now, last_status_at=claim.last_status_at)
        except ValueError:
            return 0  # ids outside the adapter's id format: nothing is closed by absence
        if result.rate_limited or result.deferred or result.error:
            return 0
        with transaction(self.factory) as session:
            return apply_statuses(session, claim.source_id, result.statuses, now=now)


def _asdict(report: PassReport) -> dict[str, Any]:
    return {name: getattr(report, name) for name in PassReport.__slots__}
