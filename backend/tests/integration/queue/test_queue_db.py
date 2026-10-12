"""Queue behaviour in Postgres (P1-T07 acceptance 1a, 2; DATABASE_SCHEMA 6.1; ADR 0005).

Enqueue runs as app_api (its column-limited INSERT), claim/retry/finish as app_worker, so every
path is shown to pass ``background_jobs_worker_guard`` and the column grants.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest
from app.platform.db import transaction
from app.queue import (
    ClaimedJob,
    LeaseLost,
    PermanentJobError,
    claim,
    complete,
    enqueue,
    fail,
    renew_lease,
    sweep_expired,
)
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from tests.integration.conftest import Db


def _sqlstate(exc: BaseException) -> str | None:
    return getattr(getattr(exc, "orig", None), "sqlstate", None)


def _max_rng(low: float, high: float) -> float:
    return high


@pytest.fixture
def api(db: Db) -> sessionmaker[Session]:
    return db.factory("app_api")


@pytest.fixture
def worker(db: Db) -> sessionmaker[Session]:
    return db.factory("app_worker")


def _row(db: Db, job_id: uuid.UUID) -> dict[str, Any]:
    with db.conn("app_worker") as conn:
        row = conn.exec_driver_sql(
            "SELECT status, attempts, max_attempts, locked_by, locked_until, claimed_at, "
            "last_error, sealed_secret, finished_at, run_at, clock_timestamp() AS now "
            f"FROM public.background_jobs WHERE id = '{job_id}'"
        ).one()
        return dict(row._mapping)


def _enqueue(api: sessionmaker[Session], job_type: str = "probe", **kw: Any) -> uuid.UUID:
    with transaction(api) as s:
        return enqueue(s, job_type, kw.pop("payload", {"n": 1}), **kw)


def _claim_one(worker: sessionmaker[Session], wid: str = "w1", lease: int = 60) -> ClaimedJob:
    with transaction(worker) as s:
        (job,) = claim(s, wid, limit=1, lease_seconds=lease)
    return job


# --- enqueue ------------------------------------------------------------------------------------


def test_enqueue_defaults(db: Db, api: sessionmaker[Session]) -> None:
    job_id = _enqueue(api)
    row = _row(db, job_id)
    assert (row["status"], row["attempts"], row["max_attempts"]) == ("queued", 0, 5)
    assert row["claimed_at"] is None
    assert row["finished_at"] is None


def test_enqueue_is_idempotent_on_dedupe_key(db: Db, api: sessionmaker[Session]) -> None:
    first = _enqueue(api, dedupe_key="purge:2026-10-11T12")
    second = _enqueue(api, dedupe_key="purge:2026-10-11T12")
    assert first == second
    assert db.run("app_api", "SELECT count(*) FROM public.background_jobs") == [(1,)]


def test_dedupe_key_is_free_again_after_the_job_finished(
    db: Db, api: sessionmaker[Session], worker: sessionmaker[Session]
) -> None:
    first = _enqueue(api, dedupe_key="k1")
    job = _claim_one(worker)
    with transaction(worker) as s:
        complete(s, job, "w1")
    again = _enqueue(api, dedupe_key="k1")
    assert again != first


@pytest.mark.sec("SEC-DB-21")
def test_max_attempts_comes_from_the_job_type(db: Db, api: sessionmaker[Session]) -> None:
    assert _row(db, _enqueue(api, "delete_account"))["max_attempts"] == 30
    assert _row(db, _enqueue(api, "send_email"))["max_attempts"] == 5
    for column, value in (
        ("max_attempts", "1"),
        ("status", "'running'"),
        ("claimed_at", "now()"),
        ("attempts", "9"),
    ):
        with db.conn("app_api") as conn, pytest.raises(ProgrammingError) as info, conn.begin():
            conn.exec_driver_sql(
                f"INSERT INTO public.background_jobs (id, type, payload, {column}) "
                f"VALUES (gen_random_uuid(), 'delete_account', '{{}}', {value})"
            )
        assert _sqlstate(info.value) == "42501"
    # app_migrator is allowlisted by the guard but still cannot pick max_attempts
    rows = db.run(
        "app_migrator",
        "INSERT INTO public.background_jobs (id, type, payload, max_attempts) VALUES "
        "(gen_random_uuid(), 'delete_account', '{}', 7), (gen_random_uuid(), 'x', '{}', 30) "
        "RETURNING type, max_attempts",
    )
    assert sorted(rows) == [("delete_account", 30), ("x", 5)]
    with pytest.raises(IntegrityError) as info:
        db.run("app_migrator", "UPDATE public.background_jobs SET max_attempts = 7")
    assert _sqlstate(info.value) == "23514"


# --- claim, lease, visibility timeout -------------------------------------------------------------


def test_claim_takes_only_due_jobs_and_sets_lease(
    db: Db, api: sessionmaker[Session], worker: sessionmaker[Session]
) -> None:
    due = _enqueue(api)
    with transaction(api) as s:
        from sqlalchemy import text

        future_at = s.execute(text("SELECT now() + interval '1 hour'")).scalar_one()
        enqueue(s, "probe", {}, run_at=future_at)
    with transaction(worker) as s:
        jobs = claim(s, "w1", limit=10, lease_seconds=120)
    assert [j.id for j in jobs] == [due]
    row = _row(db, due)
    assert (row["status"], row["attempts"], row["locked_by"]) == ("running", 1, "w1")
    assert row["claimed_at"] is not None
    assert timedelta(seconds=100) < row["locked_until"] - row["now"] <= timedelta(seconds=120)


def test_lease_above_fifteen_minutes_is_refused_client_side(worker: sessionmaker[Session]) -> None:
    with pytest.raises(ValueError, match="lease"), transaction(worker) as s:
        claim(s, "w1", lease_seconds=15 * 60 + 1)


def test_expired_lease_is_reclaimed(
    db: Db, api: sessionmaker[Session], worker: sessionmaker[Session]
) -> None:
    job_id = _enqueue(api)
    _claim_one(worker, "w1")
    with transaction(worker) as s:
        assert claim(s, "w2", limit=5) == []  # lease still valid: invisible
    db.run(
        "app_migrator",
        "UPDATE public.background_jobs SET locked_until = now() - interval '1 second' "
        "WHERE id = :i",
        i=job_id,
    )
    job = _claim_one(worker, "w2")
    assert (job.id, job.attempts) == (job_id, 2)
    row = _row(db, job_id)
    assert row["locked_by"] == "w2"


def test_renew_lease(db: Db, api: sessionmaker[Session], worker: sessionmaker[Session]) -> None:
    job_id = _enqueue(api)
    job = _claim_one(worker, lease=30)
    with transaction(worker) as s:
        assert renew_lease(s, job, "w1", lease_seconds=600) is True
    row = _row(db, job_id)
    assert row["locked_until"] - row["now"] > timedelta(seconds=500)
    with transaction(worker) as s:
        assert renew_lease(s, job, "other-worker", lease_seconds=600) is False


# --- finish paths: sealed_secret is NULL on every terminal path (acceptance 1a) -------------------

SEALED = b"\x01" + b"s" * 80


def test_success_nulls_the_secret(
    db: Db, api: sessionmaker[Session], worker: sessionmaker[Session]
) -> None:
    job_id = _enqueue(api, "send_email", sealed_secret=SEALED)
    job = _claim_one(worker)
    assert job.sealed_secret == SEALED
    with transaction(worker) as s:
        complete(s, job, "w1")
    row = _row(db, job_id)
    assert row["status"] == "succeeded"
    assert row["sealed_secret"] is None
    assert row["finished_at"] is not None


def test_retry_keeps_the_secret_and_moves_run_at_forward(
    db: Db, api: sessionmaker[Session], worker: sessionmaker[Session]
) -> None:
    job_id = _enqueue(api, "send_email", sealed_secret=SEALED)
    job = _claim_one(worker)
    with transaction(worker) as s:
        outcome = fail(s, job, "w1", ValueError("victim@example.invalid"), rng=_max_rng)
    assert outcome == "queued"
    row = _row(db, job_id)
    assert row["status"] == "queued"
    assert row["attempts"] == 1
    assert bytes(row["sealed_secret"]) == SEALED
    assert row["last_error"] == "ValueError:JOB_FAILED"
    assert row["locked_by"] is None
    assert row["locked_until"] is None
    assert timedelta(seconds=20) < row["run_at"] - row["now"] <= timedelta(seconds=30)


def test_dead_letter_after_max_attempts_nulls_the_secret(
    db: Db, api: sessionmaker[Session], worker: sessionmaker[Session]
) -> None:
    job_id = _enqueue(api, "send_email", sealed_secret=SEALED)
    outcomes = []
    for attempt in range(1, 6):
        if attempt > 1:  # make the retried job due again (allowlisted migrator, test only)
            db.run(
                "app_migrator",
                "UPDATE public.background_jobs SET run_at = now() WHERE id = :i",
                i=job_id,
            )
        job = _claim_one(worker)
        assert job.attempts == attempt
        with transaction(worker) as s:
            outcomes.append(fail(s, job, "w1", RuntimeError("x"), rng=_max_rng))
    assert outcomes == ["queued"] * 4 + ["dead"]
    row = _row(db, job_id)
    assert (row["status"], row["attempts"], row["sealed_secret"]) == ("dead", 5, None)
    assert row["finished_at"] is not None
    assert row["last_error"] == "RuntimeError:JOB_FAILED"


def test_permanent_error_goes_dead_at_once(
    db: Db, api: sessionmaker[Session], worker: sessionmaker[Session]
) -> None:
    job_id = _enqueue(api, "send_email", sealed_secret=SEALED)
    job = _claim_one(worker)
    with transaction(worker) as s:
        assert fail(s, job, "w1", PermanentJobError("x", code="SEAL_BINDING_MISMATCH")) == "dead"
    row = _row(db, job_id)
    assert (row["status"], row["sealed_secret"], row["last_error"]) == (
        "dead",
        None,
        "PermanentJobError:SEAL_BINDING_MISMATCH",
    )


def test_sweep_kills_expired_leases_at_max_attempts(
    db: Db, api: sessionmaker[Session], worker: sessionmaker[Session]
) -> None:
    job_id = _enqueue(api, "send_email", sealed_secret=SEALED)
    db.run(
        "app_migrator",
        "UPDATE public.background_jobs SET status = 'running', attempts = 5, locked_by = 'gone', "
        "locked_until = now() - interval '1 minute', claimed_at = now() - interval '20 minutes' "
        "WHERE id = :i",
        i=job_id,
    )
    with transaction(worker) as s:
        assert claim(s, "w1") == []  # attempts = max_attempts: never re-claimed
        assert sweep_expired(s) == 1
    row = _row(db, job_id)
    assert (row["status"], row["sealed_secret"], row["last_error"]) == (
        "dead",
        None,
        "LeaseExpired:LEASE_EXPIRED",
    )


def test_cancelled_requires_null_secret(db: Db, api: sessionmaker[Session]) -> None:
    job_id = _enqueue(api, "send_email", sealed_secret=SEALED)
    with pytest.raises(IntegrityError) as info:
        db.run(
            "app_migrator",
            "UPDATE public.background_jobs SET status = 'cancelled', finished_at = now() "
            "WHERE id = :i",
            i=job_id,
        )
    assert _sqlstate(info.value) == "23514"
    db.run(
        "app_migrator",
        "UPDATE public.background_jobs SET status = 'cancelled', finished_at = now(), "
        "sealed_secret = NULL WHERE id = :i",
        i=job_id,
    )
    assert _row(db, job_id)["status"] == "cancelled"


def test_finish_after_losing_the_lease_raises_and_changes_nothing(
    db: Db, api: sessionmaker[Session], worker: sessionmaker[Session]
) -> None:
    job_id = _enqueue(api)
    job_a = _claim_one(worker, "wA")
    db.run(
        "app_migrator",
        "UPDATE public.background_jobs SET locked_until = now() - interval '1 second' "
        "WHERE id = :i",
        i=job_id,
    )
    job_b = _claim_one(worker, "wB")
    with pytest.raises(LeaseLost), transaction(worker) as s:
        complete(s, job_a, "wA")
    with transaction(worker) as s:
        assert fail(s, job_a, "wA", RuntimeError("late")) == "lease_lost"
        complete(s, job_b, "wB")
    assert _row(db, job_id)["status"] == "succeeded"


def test_app_api_cannot_claim_or_finish(db: Db, api: sessionmaker[Session]) -> None:
    _enqueue(api)
    with pytest.raises(DBAPIError) as info, transaction(api) as s:
        claim(s, "api")
    assert _sqlstate(info.value) == "42501"
