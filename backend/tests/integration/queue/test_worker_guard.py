"""``background_jobs_worker_guard`` and ``retention_purge`` (SEC-DB-22; DATABASE_SCHEMA 6.1 M-3).

Rows are arranged by app_migrator (on the guard's allowlist); every assertion statement runs as
app_worker, or as a scratch role that is on no list (deny-by-default).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy.exc import DBAPIError

from tests.integration.conftest import Db

pytestmark = pytest.mark.sec("SEC-DB-22")

SEALED = "'\\x01aa'::bytea"


def _sqlstate(exc: BaseException) -> str | None:
    return getattr(getattr(exc, "orig", None), "sqlstate", None)


def _job(db: Db, **cols: str) -> uuid.UUID:
    """Insert one row as app_migrator; values are SQL expressions (test-controlled)."""
    job_id = uuid.uuid4()
    values = {"id": f"'{job_id}'", "type": "'send_email'", "payload": "'{}'"}
    values.update(cols)
    names = ", ".join(values)
    db.run(
        "app_migrator",
        f"INSERT INTO public.background_jobs ({names}) VALUES ({', '.join(values.values())})",
    )
    return job_id


def _running(db: Db, **cols: str) -> uuid.UUID:
    base = {
        "status": "'running'",
        "attempts": "1",
        "locked_by": "'w1'",
        "locked_until": "clock_timestamp() + interval '5 minutes'",
        "claimed_at": "clock_timestamp() - interval '1 minute'",
        "run_at": "now() - interval '2 minutes'",
        "sealed_secret": SEALED,
    }
    base.update(cols)
    return _job(db, **base)


def _as_worker(db: Db, sql: str, job_id: uuid.UUID) -> list[tuple[Any, ...]]:
    return db.run("app_worker", sql.replace(":id", f"'{job_id}'"))


def _refused(db: Db, sql: str, job_id: uuid.UUID, role: str = "app_worker") -> None:
    with pytest.raises(DBAPIError) as info:
        db.run(role, sql.replace(":id", f"'{job_id}'"))
    assert _sqlstate(info.value) == "42501", sql


def _get(db: Db, job_id: uuid.UUID, column: str) -> Any:
    return db.run(
        "app_migrator", f"SELECT {column} FROM public.background_jobs WHERE id = '{job_id}'"
    )[0][0]


CLAIM = (
    "UPDATE public.background_jobs SET status = 'running', attempts = attempts + 1, "
    "locked_by = 'w2', locked_until = clock_timestamp() + interval '10 minutes' WHERE id = :id"
)


# --- allowed transitions ------------------------------------------------------------------------


def test_claim_sets_claimed_at(db: Db) -> None:
    job_id = _job(db, run_at="now() - interval '1 second'")
    _as_worker(db, CLAIM, job_id)
    assert _get(db, job_id, "status") == "running"
    assert _get(db, job_id, "attempts") == 1
    claimed = _get(db, job_id, "claimed_at")
    assert claimed is not None
    assert _get(db, job_id, "clock_timestamp() - claimed_at < interval '5 seconds'")


def test_expired_lease_reclaim_resets_claimed_at(db: Db) -> None:
    job_id = _running(
        db,
        locked_until="clock_timestamp() - interval '1 second'",
        claimed_at="clock_timestamp() - interval '3 hours'",
    )
    _as_worker(db, CLAIM, job_id)
    assert _get(db, job_id, "attempts") == 2
    assert _get(db, job_id, "clock_timestamp() - claimed_at < interval '5 seconds'")


def test_renewal_within_cap(db: Db) -> None:
    job_id = _running(db)
    _as_worker(
        db,
        "UPDATE public.background_jobs SET locked_until = clock_timestamp() + interval '14 minutes' "
        "WHERE id = :id",
        job_id,
    )


def test_retry_and_finish_paths(db: Db) -> None:
    retry = _running(db)
    _as_worker(
        db,
        "UPDATE public.background_jobs SET status = 'queued', locked_by = NULL, "
        "locked_until = NULL, run_at = clock_timestamp() + interval '59 minutes', "
        "last_error = 'X:Y' WHERE id = :id",
        retry,
    )
    for final in ("succeeded", "dead"):
        job_id = _running(db)
        _as_worker(
            db,
            f"UPDATE public.background_jobs SET status = '{final}', finished_at = clock_timestamp(), "
            "sealed_secret = NULL, last_error = 'X:Y' WHERE id = :id",
            job_id,
        )
        assert _get(db, job_id, "sealed_secret") is None


# --- refused changes ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("setup", "sql"),
    [
        # claim must add exactly one attempt
        (
            {},
            "UPDATE public.background_jobs SET status = 'running', locked_by = 'w', locked_until = clock_timestamp() + interval '1 minute' WHERE id = :id",
        ),
        (
            {},
            "UPDATE public.background_jobs SET status = 'running', attempts = attempts + 2, locked_by = 'w', locked_until = clock_timestamp() + interval '1 minute' WHERE id = :id",
        ),
        # claim needs a holder, a lease of at most 15 minutes, and leaves run_at alone
        (
            {},
            "UPDATE public.background_jobs SET status = 'running', attempts = attempts + 1, locked_until = clock_timestamp() + interval '1 minute' WHERE id = :id",
        ),
        (
            {},
            "UPDATE public.background_jobs SET status = 'running', attempts = attempts + 1, locked_by = 'w', locked_until = clock_timestamp() + interval '16 minutes' WHERE id = :id",
        ),
        (
            {},
            "UPDATE public.background_jobs SET status = 'running', attempts = attempts + 1, locked_by = 'w', locked_until = clock_timestamp() + interval '1 minute', run_at = now() - interval '1 day' WHERE id = :id",
        ),
        # claim of a job that is not due yet
        ({"run_at": "clock_timestamp() + interval '1 hour'"}, CLAIM),
        # claim at attempts = max_attempts
        ({"attempts": "5"}, CLAIM),
        # claim must not touch the secret
        (
            {"sealed_secret": SEALED},
            "UPDATE public.background_jobs SET status = 'running', attempts = attempts + 1, locked_by = 'w', locked_until = clock_timestamp() + interval '1 minute', sealed_secret = '\\x02bb' WHERE id = :id",
        ),
        # skipping running, cancelling, no-op updates of a queued row
        (
            {},
            "UPDATE public.background_jobs SET status = 'succeeded', finished_at = clock_timestamp() WHERE id = :id",
        ),
        (
            {},
            "UPDATE public.background_jobs SET status = 'cancelled', finished_at = clock_timestamp() WHERE id = :id",
        ),
        ({}, "UPDATE public.background_jobs SET last_error = 'X:Y' WHERE id = :id"),
        (
            {},
            "UPDATE public.background_jobs SET run_at = clock_timestamp() + interval '1 day' WHERE id = :id",
        ),
    ],
)
def test_refused_on_queued_rows(db: Db, setup: dict[str, str], sql: str) -> None:
    job_id = _job(db, **{"run_at": "now() - interval '1 second'", **setup})
    _refused(db, sql, job_id)


@pytest.mark.parametrize(
    ("setup", "sql"),
    [
        # renewal past the 2-hour cap from claimed_at
        (
            {"claimed_at": "clock_timestamp() - interval '2 hours 1 second'"},
            "UPDATE public.background_jobs SET locked_until = clock_timestamp() + interval '1 minute' WHERE id = :id",
        ),
        (
            {"claimed_at": "clock_timestamp() - interval '2 hours'"},
            "UPDATE public.background_jobs SET locked_until = clock_timestamp() + interval '1 minute' WHERE id = :id",
        ),
        # renewal may not extend beyond claimed_at + 2 hours, nor more than 15 minutes ahead
        (
            {"claimed_at": "clock_timestamp() - interval '1 hour 55 minutes'"},
            "UPDATE public.background_jobs SET locked_until = clock_timestamp() + interval '10 minutes' WHERE id = :id",
        ),
        (
            {},
            "UPDATE public.background_jobs SET locked_until = clock_timestamp() + interval '16 minutes' WHERE id = :id",
        ),
        # renewal changes nothing else
        (
            {},
            "UPDATE public.background_jobs SET locked_until = clock_timestamp() + interval '1 minute', attempts = attempts + 1 WHERE id = :id",
        ),
        (
            {},
            "UPDATE public.background_jobs SET locked_until = clock_timestamp() + interval '1 minute', locked_by = 'thief' WHERE id = :id",
        ),
        (
            {},
            "UPDATE public.background_jobs SET locked_until = clock_timestamp() + interval '1 minute', last_error = 'X:Y' WHERE id = :id",
        ),
        ({}, "UPDATE public.background_jobs SET sealed_secret = '\\x02bb' WHERE id = :id"),
        ({}, "UPDATE public.background_jobs SET sealed_secret = NULL WHERE id = :id"),
        # retry: forward only, at most one hour, attempts unchanged, lease released
        (
            {},
            "UPDATE public.background_jobs SET status = 'queued', locked_by = NULL, locked_until = NULL, run_at = clock_timestamp() - interval '1 second' WHERE id = :id",
        ),
        (
            {},
            "UPDATE public.background_jobs SET status = 'queued', locked_by = NULL, locked_until = NULL, run_at = clock_timestamp() + interval '61 minutes' WHERE id = :id",
        ),
        (
            {},
            "UPDATE public.background_jobs SET status = 'queued', locked_by = NULL, locked_until = NULL, run_at = clock_timestamp() + interval '1 minute', attempts = 0 WHERE id = :id",
        ),
        (
            {},
            "UPDATE public.background_jobs SET status = 'queued', locked_until = NULL, run_at = clock_timestamp() + interval '1 minute' WHERE id = :id",
        ),
        (
            {},
            "UPDATE public.background_jobs SET status = 'queued', locked_by = NULL, locked_until = NULL, run_at = clock_timestamp() + interval '1 minute', sealed_secret = NULL WHERE id = :id",
        ),
        (
            {"attempts": "5"},
            "UPDATE public.background_jobs SET status = 'queued', locked_by = NULL, locked_until = NULL, run_at = clock_timestamp() + interval '1 minute' WHERE id = :id",
        ),
        # finish: finished_at required, secret must go, attempts and run_at frozen
        (
            {},
            "UPDATE public.background_jobs SET status = 'succeeded', sealed_secret = NULL WHERE id = :id",
        ),
        (
            {},
            "UPDATE public.background_jobs SET status = 'succeeded', finished_at = clock_timestamp() WHERE id = :id",
        ),
        (
            {},
            "UPDATE public.background_jobs SET status = 'dead', finished_at = clock_timestamp(), sealed_secret = NULL, attempts = 0 WHERE id = :id",
        ),
        (
            {},
            "UPDATE public.background_jobs SET status = 'succeeded', finished_at = clock_timestamp(), sealed_secret = NULL, run_at = clock_timestamp() WHERE id = :id",
        ),
        # a worker cannot cancel
        (
            {},
            "UPDATE public.background_jobs SET status = 'cancelled', finished_at = clock_timestamp(), sealed_secret = NULL WHERE id = :id",
        ),
    ],
)
def test_refused_on_running_rows(db: Db, setup: dict[str, str], sql: str) -> None:
    job_id = _running(db, **setup)
    _refused(db, sql, job_id)


@pytest.mark.parametrize("terminal", ["succeeded", "dead", "cancelled"])
@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE public.background_jobs SET status = 'queued', finished_at = NULL WHERE id = :id",
        "UPDATE public.background_jobs SET last_error = 'X:Y' WHERE id = :id",
        CLAIM,
    ],
)
def test_terminal_rows_are_frozen(db: Db, terminal: str, sql: str) -> None:
    job_id = _job(db, status=f"'{terminal}'", finished_at="now()", attempts="1")
    _refused(db, sql, job_id)


def test_worker_cannot_write_protected_columns(db: Db) -> None:
    job_id = _running(db)
    for column, value in (
        ("claimed_at", "now()"),
        ("max_attempts", "30"),
        ("type", "'delete_account'"),
        ("payload", "'{}'"),
        ("id", "gen_random_uuid()"),
        ("dedupe_key", "'k'"),
        ("created_at", "now()"),
    ):
        _refused(db, f"UPDATE public.background_jobs SET {column} = {value} WHERE id = :id", job_id)


def test_delete_is_refused_even_after_a_mistaken_grant(db: Db) -> None:
    job_id = _job(db, status="'succeeded'", finished_at="now() - interval '90 days'")
    _refused(db, "DELETE FROM public.background_jobs WHERE id = :id", job_id)  # no grant
    db.run("app_migrator", "GRANT DELETE ON public.background_jobs TO app_worker")
    _refused(db, "DELETE FROM public.background_jobs WHERE id = :id", job_id)  # guard
    assert _get(db, job_id, "count(*) OVER ()") == 1


@pytest.fixture
def scratch_role(db: Db) -> Iterator[str]:
    role = f"oos_scratch_{uuid.uuid4().hex[:10]}"
    db.admin(
        f"CREATE ROLE {role} NOLOGIN",
        f"GRANT SELECT, UPDATE, DELETE ON public.background_jobs TO {role}",
    )
    try:
        yield role
    finally:
        db.admin(f"REVOKE ALL ON public.background_jobs FROM {role}", f"DROP ROLE {role}")


def test_deny_by_default_for_a_role_on_no_list(db: Db, scratch_role: str) -> None:
    queued = _job(db, run_at="now() - interval '1 second'")
    for sql in (
        "UPDATE public.background_jobs SET status = 'cancelled', finished_at = now() WHERE id = :id",
        "UPDATE public.background_jobs SET status = 'succeeded', finished_at = now() WHERE id = :id",
        "DELETE FROM public.background_jobs WHERE id = :id",
    ):
        with pytest.raises(Exception, match="background_jobs_worker_guard"):
            db.admin(f"SET ROLE {scratch_role}; " + sql.replace(":id", f"'{queued}'"))
    # the same role passes only an allowed transition (a claim)
    db.admin(f"SET ROLE {scratch_role}; " + CLAIM.replace(":id", f"'{queued}'"))
    # the allowlisted owner CLI role may cancel
    db.run(
        "app_migrator",
        "UPDATE public.background_jobs SET status = 'cancelled', finished_at = now(), "
        "sealed_secret = NULL WHERE id = :i",
        i=queued,
    )


# --- retention_purge -------------------------------------------------------------------------------


def test_retention_purge_boundaries(db: Db) -> None:
    old_done = [
        _job(db, status=f"'{s}'", finished_at="now() - interval '30 days 1 minute'")
        for s in ("succeeded", "dead", "cancelled")
    ]
    young_done = _job(db, status="'succeeded'", finished_at="now() - interval '29 days 23 hours'")
    old_queued = _job(
        db, created_at="now() - interval '400 days'", run_at="now() - interval '400 days'"
    )
    old_running = _running(db)
    db.run(
        "app_migrator",
        "INSERT INTO public.auth_failure_events (id, occurred_at, event, key_hash) VALUES "
        "(gen_random_uuid(), now() - interval '7 days 1 minute', 'login_failed', sha256('a')), "
        "(gen_random_uuid(), now() - interval '6 days 23 hours', 'rate_limited', sha256('b'))",
    )
    rows = db.run("app_worker", "SELECT * FROM public.retention_purge()")
    assert rows == [(3, 1, 0)]
    remaining = {r[0] for r in db.run("app_migrator", "SELECT id FROM public.background_jobs")}
    assert remaining == {young_done, old_queued, old_running}
    assert not remaining & set(old_done)
    assert db.run("app_migrator", "SELECT event FROM public.auth_failure_events") == [
        ("rate_limited",)
    ]


@pytest.mark.parametrize("role", ["app_api"])
def test_retention_purge_is_worker_only(db: Db, role: str) -> None:
    with pytest.raises(DBAPIError) as info:
        db.run(role, "SELECT * FROM public.retention_purge()")
    assert _sqlstate(info.value) == "42501"


@pytest.mark.parametrize("table", ["background_jobs", "auth_failure_events"])
def test_worker_has_no_direct_delete(db: Db, table: str) -> None:
    with pytest.raises(DBAPIError) as info:
        db.run("app_worker", f"DELETE FROM public.{table}")
    assert _sqlstate(info.value) == "42501"
