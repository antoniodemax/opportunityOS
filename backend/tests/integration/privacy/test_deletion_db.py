"""``delete_user`` and ``deletion_sla_status`` at the database level (P1-T21; DATABASE_SCHEMA 6.3).

SEC-DB-13: every refusal case, single use, the hourly cap, app_api cannot execute.
SEC-DB-21: the deletion-status mail wait, the 24-hour cap, ``max_attempts = 30``, hourly retry.
SEC-DB-23: the stale-deletion SLA monitor (counts only) and its worker WARNING event.
"""

from __future__ import annotations

import importlib
import json
import logging
import secrets
import threading
import uuid
from datetime import datetime, timedelta

import pytest
from app.platform.registry import USER_OWNED
from app.worker.handlers import build_handlers
from app.worker.loop import Worker
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from tests.integration.conftest import Db, add_user

privacy_migration = importlib.import_module("migrations.versions.0007_privacy")


def _as_user(db: Db, uid: uuid.UUID, sql: str, **params: object) -> None:
    with db.conn("app_migrator") as conn, conn.begin():
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(uid)})
        conn.execute(text(sql), params)


def _request(
    db: Db,
    *,
    ago: timedelta = timedelta(hours=2),
    user_status: str = "deletion_requested",
    req_status: str = "queued",
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    uid, principal = add_user(db, verified=True, status=user_status)
    rid = uuid.uuid4()
    db.run(
        "app_migrator",
        "INSERT INTO public.deletion_requests (id, user_audit_principal, requested_at, status, "
        "status_token_hash) VALUES (:i, :p, now() - make_interval(secs => :s), :st, :h)",
        i=rid,
        p=principal,
        s=ago.total_seconds(),
        st=req_status,
        h=secrets.token_bytes(32),
    )
    return uid, principal, rid


def _session(db: Db, uid: uuid.UUID, *, revoked: bool) -> None:
    _as_user(
        db,
        uid,
        "INSERT INTO public.sessions (id, user_id, token_hash, created_at, last_seen_at, "
        "idle_expires_at, absolute_expires_at, revoked_at) VALUES (:i, :u, :h, now(), now(), "
        "now() + interval '30 minutes', now() + interval '8 hours', "
        "CASE WHEN :r THEN now() END)",
        i=uuid.uuid4(),
        u=uid,
        h=secrets.token_bytes(32),
        r=revoked,
    )


def _mail(db: Db, uid: uuid.UUID, rid: uuid.UUID, template: str = "deletion_status") -> uuid.UUID:
    job = uuid.uuid4()
    payload = {"template": template, "user_id": str(uid), "deletion_request_id": str(rid)}
    db.run(
        "app_api",
        "INSERT INTO public.background_jobs (id, type, payload, sealed_secret) "
        "VALUES (:i, 'send_email', CAST(:p AS jsonb), :s)",
        i=job,
        p=json.dumps(payload),
        s=b"\x01sealed-placeholder",
    )
    return job


def _delete(db: Db, rid: uuid.UUID) -> tuple[str, bytes | None]:
    row = db.run("app_worker", "SELECT outcome, principal_hash FROM public.delete_user(:r)", r=rid)
    outcome, digest = row[0]
    return str(outcome), None if digest is None else bytes(digest)


def _status(db: Db, rid: uuid.UUID) -> str:
    return str(
        db.run("postgres", "SELECT status FROM public.deletion_requests WHERE id = :r", r=rid)[0][0]
    )


def _user_exists(db: Db, uid: uuid.UUID) -> bool:
    return bool(db.run("postgres", "SELECT count(*) FROM public.users WHERE id = :u", u=uid)[0][0])


@pytest.mark.sec("SEC-DB-13")
def test_delete_user_refuses_every_ineligible_request(db: Db) -> None:
    assert _delete(db, uuid.uuid4()) == ("not_eligible", None)  # unknown id
    young_uid, _, young = _request(db, ago=timedelta(minutes=5))  # inside the 60-min grace
    assert _delete(db, young) == ("not_eligible", None)
    active_uid, _, active = _request(db, user_status="active")
    assert _delete(db, active) == ("not_eligible", None)
    live_uid, _, live = _request(db)
    _session(db, live_uid, revoked=False)
    assert _delete(db, live) == ("not_eligible", None)
    cancelled_uid, _, cancelled = _request(db, req_status="cancelled")
    assert _delete(db, cancelled) == ("not_eligible", None)
    for uid in (young_uid, active_uid, live_uid, cancelled_uid):
        assert _user_exists(db, uid)
    for rid in (young, active, live):
        assert _status(db, rid) == "queued"


@pytest.mark.sec("SEC-DB-13")
def test_app_api_cannot_execute_the_purge_definers(db: Db) -> None:
    for sql in (
        "SELECT * FROM public.delete_user(gen_random_uuid())",
        "SELECT * FROM public.deletion_sla_status()",
    ):
        with pytest.raises(ProgrammingError, match="permission denied"):
            db.run("app_api", sql)
    with pytest.raises(ProgrammingError, match="permission denied"):
        db.run("app_worker", "SELECT public.deletion_status_lookup('\\x00'::bytea)")
    with pytest.raises(ProgrammingError, match="permission denied"):
        db.run("app_api", "SELECT * FROM public.deletion_requests")


@pytest.mark.sec("SEC-DB-13")
def test_delete_user_is_single_use_and_removes_every_user_row(db: Db) -> None:
    uid, principal, rid = _request(db)
    other, _ = add_user(db, verified=True)
    _session(db, uid, revoked=True)
    _session(db, other, revoked=False)
    queued_other_mail = _mail(db, uid, rid, template="reset_password")
    outcome, digest = _delete(db, rid)
    assert outcome == "completed"
    import hashlib

    assert digest == hashlib.sha256(str(principal).encode()).digest()
    assert _status(db, rid) == "completed"
    # registry-driven: no U/C table has a row keyed to the user
    for name, entry in USER_OWNED.items():
        column = entry.owner_column or "user_id"
        left = db.run("postgres", f"SELECT count(*) FROM {name} WHERE {column} = :u", u=uid)
        assert left == [(0,)], name
    assert _user_exists(db, other)
    # the user's other queued mail is cancelled and its row removed with the user (review M-2)
    assert (
        db.run(
            "postgres", "SELECT 1 FROM public.background_jobs WHERE id = :j", j=queued_other_mail
        )
        == []
    )
    # audited on the system chain, details carry ids only
    events = db.run(
        "postgres",
        "SELECT scope, details->>'deletion_request_id' FROM public.audit_events "
        "WHERE action = 'privacy.user_deleted'",
    )
    assert events == [("system", str(rid))]
    # a retry after completion changes nothing
    assert _delete(db, rid) == ("not_eligible", None)
    assert (
        len(
            db.run(
                "postgres",
                "SELECT 1 FROM public.audit_events WHERE action = 'privacy.user_deleted'",
            )
        )
        == 1
    )


def test_delete_order_covers_every_user_owned_table() -> None:
    """New U/C tables must be added to ``delete_user`` (6.3 step 5) in the same PR."""
    covered = {f"public.{t}" for t in privacy_migration.DELETE_ORDER} | {"public.users"}
    assert set(USER_OWNED) == covered


@pytest.mark.sec("SEC-DB-13")
def test_hourly_cap_returns_rate_limited_and_changes_nothing(db: Db) -> None:
    db.admin("UPDATE public.system_settings SET deletion_max_per_hour = 1")
    _, _, first = _request(db)
    assert _delete(db, first)[0] == "completed"
    uid, _, second = _request(db)
    assert _delete(db, second) == ("rate_limited", None)
    assert _status(db, second) == "queued"
    assert _user_exists(db, uid)


@pytest.mark.sec("SEC-DB-21")
def test_pending_deletion_mail_blocks_the_purge_until_terminal_or_24_hours(db: Db) -> None:
    uid, _, rid = _request(db)
    mail = _mail(db, uid, rid)
    assert _delete(db, rid) == ("not_eligible", None)
    db.run(
        "app_migrator",
        "UPDATE public.background_jobs SET status = 'succeeded', finished_at = now(), "
        "sealed_secret = NULL WHERE id = :j",
        j=mail,
    )
    assert _delete(db, rid)[0] == "completed"
    # a mail still queued after 24 hours no longer blocks; it is removed with the purge
    uid2, _, rid2 = _request(db, ago=timedelta(hours=25))
    stuck = _mail(db, uid2, rid2)
    assert _delete(db, rid2)[0] == "completed"
    assert db.run("postgres", "SELECT 1 FROM public.background_jobs WHERE id = :j", j=stuck) == []


@pytest.mark.sec("SEC-DB-21")
def test_delete_account_job_has_30_attempts_and_retries_hourly_until_the_cap(
    db: Db, tmp_path: object
) -> None:
    from pathlib import Path

    uid, _, rid = _request(db)
    mail = _mail(db, uid, rid)
    # held queued (not due, so this worker cannot deliver it first): the purge must wait
    db.run(
        "app_migrator",
        "UPDATE public.background_jobs SET run_at = now() + interval '2 days' WHERE id = :j",
        j=mail,
    )
    job = uuid.uuid4()
    db.run(
        "app_api",
        "INSERT INTO public.background_jobs (id, type, payload) "
        "VALUES (:i, 'delete_account', CAST(:p AS jsonb))",
        i=job,
        p=json.dumps({"deletion_request_id": str(rid)}),
    )
    assert db.run(
        "postgres", "SELECT max_attempts FROM public.background_jobs WHERE id = :j", j=job
    ) == [(30,)]
    ledger = Path(str(tmp_path)) / "ledger.jsonl"
    from app.email.outbox import OutboxSender

    handlers = build_handlers(
        private_key="", sender=OutboxSender("test"), base_url="https://app.test", ledger_path=ledger
    )
    worker = Worker(db.factory("app_worker"), handlers, maintenance_interval=None)
    worker.run_once()
    row = db.run(
        "postgres",
        "SELECT status, attempts, last_error, run_at - now() > interval '59 minutes' "
        "FROM public.background_jobs WHERE id = :j",
        j=job,
    )
    assert row == [("queued", 1, "JobError:NOT_ELIGIBLE", True)]
    # 25 hours later (fake clock: the request and the retry moved back), the cap has passed
    db.admin(
        f"UPDATE public.deletion_requests SET requested_at = now() - interval '25 hours' "
        f"WHERE id = '{rid}'"
    )
    db.run("app_migrator", "UPDATE public.background_jobs SET run_at = now() WHERE id = :j", j=job)
    worker.run_once()
    assert db.run("postgres", "SELECT status FROM public.background_jobs WHERE id = :j", j=job) == [
        ("succeeded",)
    ]
    assert not _user_exists(db, uid)
    lines = ledger.read_text().splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert set(entry) == {"audit_principal_hash", "completed_at", "deletion_request_id"}
    assert entry["deletion_request_id"] == str(rid)  # T22A: replay skips cancelled ids
    assert str(uid) not in lines[0]
    # review L-3: completed_at is the database's completion time, not the worker clock
    db_completed = db.run(
        "postgres", "SELECT completed_at FROM public.deletion_requests WHERE id = :r", r=rid
    )[0][0]
    assert datetime.fromisoformat(entry["completed_at"]) == db_completed


@pytest.mark.sec("SEC-DB-23")
def test_sla_monitor_counts_and_worker_warns(db: Db, caplog: pytest.LogCaptureFixture) -> None:
    assert db.run("app_worker", "SELECT * FROM public.deletion_sla_status()") == [(0, 0, 0)]
    _request(db, ago=timedelta(hours=26))  # queued past grace + 24 h
    _request(db, ago=timedelta(hours=3), req_status="failed")
    _request(db, ago=timedelta(minutes=10))  # fresh: not overdue
    assert db.run("app_worker", "SELECT * FROM public.deletion_sla_status()") == [(1, 0, 1)]
    from app.email.outbox import OutboxSender

    worker = Worker(
        db.factory("app_worker"),
        build_handlers(private_key="", sender=OutboxSender("test"), base_url="https://app.test"),
    )
    with caplog.at_level(logging.WARNING, logger="app.worker"):
        worker.maintenance()
    stale = [r for r in caplog.records if r.getMessage() == "deletion.sla_stale"]
    assert {(getattr(r, "error_code", None), getattr(r, "count", None)) for r in stale} == {
        ("QUEUED_OVERDUE", 1),
        ("FAILED", 1),
    }


# --- T21 review fixes (M-1, M-2, L-1) ---------------------------------------------------------


@pytest.mark.sec("SEC-DB-13")
def test_concurrent_purges_never_exceed_the_hourly_cap(db: Db) -> None:
    """M-1: five purges racing on five connections complete exactly ``deletion_max_per_hour``."""
    db.admin("UPDATE public.system_settings SET deletion_max_per_hour = 1")
    requests = [_request(db)[2] for _ in range(5)]
    barrier = threading.Barrier(len(requests))
    outcomes: list[str] = []
    errors: list[BaseException] = []

    def purge(rid: uuid.UUID) -> None:
        try:
            with db.conn("app_worker") as conn, conn.begin():
                barrier.wait(timeout=30)
                row = conn.execute(
                    text("SELECT outcome FROM public.delete_user(:r)"), {"r": rid}
                ).one()
                outcomes.append(str(row[0]))
        except BaseException as exc:  # surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=purge, args=(r,)) for r in requests]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert errors == []
    assert sorted(outcomes) == [
        "completed",
        "rate_limited",
        "rate_limited",
        "rate_limited",
        "rate_limited",
    ]
    completed = db.run(
        "postgres", "SELECT count(*) FROM public.deletion_requests WHERE status = 'completed'"
    )
    assert completed == [(1,)]


@pytest.mark.sec("SEC-DB-13")
def test_a_running_job_of_the_user_blocks_the_claim(db: Db) -> None:
    """L-1: a job of the user that is mid-flight must finish (or expire) before the purge."""
    uid, _, rid = _request(db)
    job = _mail(db, uid, rid, template="reset_password")
    db.run(
        "app_migrator",
        "UPDATE public.background_jobs SET status = 'running', attempts = 1, locked_by = 'w', "
        "locked_until = now() + interval '5 minutes' WHERE id = :j",
        j=job,
    )
    assert _delete(db, rid) == ("not_eligible", None)
    assert _status(db, rid) == "queued"
    assert _user_exists(db, uid)


def _text_hits(db: Db, needles: dict[str, str]) -> list[str]:
    """Every text/jsonb/varchar column of every public table, searched for the needles."""
    cols = db.run(
        "postgres",
        "SELECT c.table_name, c.column_name FROM information_schema.columns c "
        "JOIN information_schema.tables t ON t.table_schema = c.table_schema "
        "AND t.table_name = c.table_name AND t.table_type = 'BASE TABLE' "
        "WHERE c.table_schema = 'public' AND c.data_type IN "
        "('text', 'jsonb', 'json', 'character varying', 'ARRAY', 'USER-DEFINED')",
    )
    hits: list[str] = []
    for table, column in cols:
        for label, needle in needles.items():
            found = db.run(
                "postgres",
                f'SELECT count(*) FROM public."{table}" WHERE "{column}"::text LIKE :n',
                n=f"%{needle}%",
            )
            if found[0][0]:
                hits.append(f"{label}:{table}.{column}")
    return hits


@pytest.mark.sec("SEC-DB-13")
def test_no_text_or_json_column_keeps_the_user_id_or_principal_after_the_purge(db: Db) -> None:
    """M-2: job payloads (terminal, cancelled) must not keep ``user_id`` after the purge."""
    uid, principal, rid = _request(db)
    delivered = _mail(db, uid, rid)
    db.run(
        "app_migrator",
        "UPDATE public.background_jobs SET status = 'succeeded', finished_at = now(), "
        "sealed_secret = NULL WHERE id = :j",
        j=delivered,
    )
    _mail(db, uid, rid, template="reset_password")  # still queued: cancelled by the purge
    dead = _mail(db, uid, rid, template="verify_email")
    db.run(
        "app_migrator",
        "UPDATE public.background_jobs SET status = 'dead', finished_at = now(), "
        "sealed_secret = NULL WHERE id = :j",
        j=dead,
    )
    assert _delete(db, rid)[0] == "completed"
    hits = _text_hits(db, {"uid": str(uid), "principal": str(principal)})
    # By design (DATA_INVENTORY audit_events): audit rows keep their chain scope 'u:<principal>';
    # the principal -> user mapping (audit_principals) is gone, so they are unlinkable.
    allowed = {"principal:audit_events.scope", "principal:audit_chain_heads.scope"}
    assert set(hits) - allowed == set()
