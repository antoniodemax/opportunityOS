"""Owner-CLI admin fixtures (P1-T22A): a migrated scratch DB, an app_migrator engine, seed helpers.

Rows are arranged as ``app_migrator`` (the owner CLI role) or the superuser; every admin
operation under test runs through ``app.cli_admin`` exactly as the CLI does.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, create_engine, pool, text

from tests.integration.conftest import Db, add_user
from tests.integration.ingest.conftest import _no_network

__all__ = ["_no_network"]

JOBICY_ID = uuid.UUID("0b6f3f0e-6a8e-4c39-9b8e-2f1f6e0a5c01")


@pytest.fixture
def engine(db: Db) -> Iterator[Engine]:
    eng = create_engine(db.url("app_migrator"), poolclass=pool.NullPool, hide_parameters=True)
    try:
        yield eng
    finally:
        eng.dispose()


def as_user(db: Db, uid: uuid.UUID, sql: str, **params: object) -> None:
    """A user-scoped write as app_migrator (FORCE RLS binds it too)."""
    with db.conn("app_migrator") as conn, conn.begin():
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(uid)})
        conn.execute(text(sql), params)


def add_job(db: Db, *, source_job_id: str | None = None) -> uuid.UUID:
    job_id = uuid.uuid4()
    sjid = source_job_id or f"t22a-{job_id.hex[:12]}"
    db.run(
        "app_worker",
        "INSERT INTO public.jobs (id, source_id, source_job_id, title, company, locations, "
        "canonical_url, description_text, salary_min, salary_max, salary_currency, "
        "salary_period, fetched_at, last_seen_at, raw_hash, dedup_key) VALUES (:i, :s, :sj, "
        "'Synthetic engineer', 'Synthetic Co', CAST(:loc AS jsonb), :u, 'synthetic text', 1, 2, "
        "'USD', 'year', now(), now(), :h, :d)",
        i=job_id,
        s=JOBICY_ID,
        sj=sjid,
        loc=json.dumps([{"raw": "Anywhere"}]),
        u=f"https://jobicy.com/jobs/{sjid}",
        h=hashlib.sha256(sjid.encode()).digest(),
        d=f"dedup-{sjid}",
    )
    return job_id


def save_job(db: Db, uid: uuid.UUID, job_id: uuid.UUID) -> None:
    as_user(
        db,
        uid,
        "INSERT INTO public.job_user_states (user_id, job_id, saved_at) VALUES (:u, :j, now())",
        u=uid,
        j=job_id,
    )


def add_report(db: Db, uid: uuid.UUID, job_id: uuid.UUID, note: str | None = None) -> uuid.UUID:
    rid = uuid.uuid4()
    as_user(
        db,
        uid,
        "INSERT INTO public.job_reports (id, user_id, job_id, reason, note) "
        "VALUES (:i, :u, :j, 'spam', :n)",
        i=rid,
        u=uid,
        j=job_id,
        n=note,
    )
    return rid


def add_session(db: Db, uid: uuid.UUID, *, revoked: bool = False) -> uuid.UUID:
    sid = uuid.uuid4()
    as_user(
        db,
        uid,
        "INSERT INTO public.sessions (id, user_id, token_hash, created_at, last_seen_at, "
        "idle_expires_at, absolute_expires_at, revoked_at) VALUES (:i, :u, :h, now(), now(), "
        "now() + interval '30 minutes', now() + interval '8 hours', "
        "CASE WHEN :r THEN now() END)",
        i=sid,
        u=uid,
        h=secrets.token_bytes(32),
        r=revoked,
    )
    return sid


def add_deletion_request(
    db: Db, *, status: str = "queued", user_status: str = "deletion_requested"
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """(user_id, principal, request_id) with a queued ``delete_account`` job for the request."""
    uid, principal = add_user(db, verified=True, status=user_status)
    rid = uuid.uuid4()
    db.run(
        "app_migrator",
        "INSERT INTO public.deletion_requests (id, user_audit_principal, requested_at, status, "
        "status_token_hash, completed_at) VALUES (:i, :p, now() - interval '5 minutes', :st, :h, "
        "CASE WHEN :st = 'completed' THEN now() END)",
        i=rid,
        p=principal,
        st=status,
        h=secrets.token_bytes(32),
    )
    db.run(
        "app_api",
        "INSERT INTO public.background_jobs (id, type, payload, run_at) VALUES (:i, "
        "'delete_account', CAST(:p AS jsonb), now() + interval '1 hour')",
        i=uuid.uuid4(),
        p=json.dumps({"deletion_request_id": str(rid)}),
    )
    return uid, principal, rid


def audit_rows(db: Db, action: str) -> list[tuple[object, ...]]:
    """(id, scope, actor_type, subject_type, subject_id, reason_code, details) of one action."""
    return db.run(
        "postgres",
        "SELECT id, scope, actor_type, subject_type, subject_id, reason_code, details "
        "FROM public.audit_events WHERE action = :a ORDER BY seq",
        a=action,
    )
