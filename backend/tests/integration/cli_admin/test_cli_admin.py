"""Owner-CLI admin operations against a migrated scratch DB (P1-T22A, SEC-ADM-05, M-11).

Each operation runs through ``app.cli_admin`` as ``app_migrator`` and must:
- change exactly what the matching EP-ADM write changes (through the 0008 ``cli_*`` definers);
- append ONE ``audit_append_cli`` event (``system`` chain, ``actor_type='admin'``) with the
  action and ``details`` keys of ``cli_admin.AUDIT_DETAILS`` (the HTTP routes of P1-T22 reuse
  the same definers and table, so parity is by construction);
- refuse bad input with ``CliAdminError`` and change nothing (no audit row either).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from app import cli_admin
from app.cli import ingest_fixtures
from app.cli_admin import AUDIT_DETAILS, CliAdminError
from app.platform.registry import USER_OWNED
from sqlalchemy import Engine

from tests.integration.cli_admin.conftest import (
    JOBICY_ID,
    add_deletion_request,
    add_job,
    add_report,
    add_session,
    audit_rows,
    save_job,
)
from tests.integration.conftest import Db, add_user
from tests.integration.ingest.helpers import enable_jobicy

pytestmark = pytest.mark.sec("SEC-ADM-05")


def _one_audit(db: Db, action: str) -> tuple[object, ...]:
    rows = audit_rows(db, action)
    assert len(rows) == 1, rows
    row = rows[0]
    _id, scope, actor, _st, _sid, _reason, details = row
    assert scope == "system"
    assert actor == "admin"
    assert set(details) == AUDIT_DETAILS[action], details  # type: ignore[arg-type]
    return row


def _no_admin_audit(db: Db) -> None:
    assert (
        db.run("postgres", "SELECT action FROM public.audit_events WHERE action LIKE 'admin.%'")
        == []
    )


def _source(db: Db) -> tuple[bool, str, list[str], list[str]]:
    row = db.run(
        "postgres",
        "SELECT enabled, owner_decision, allowed_hosts, listing_hosts FROM public.sources "
        "WHERE key = 'jobicy'",
    )[0]
    return bool(row[0]), str(row[1]), list(row[2]), list(row[3])


# --- source enable / disable (EP-ADM-03) --------------------------------------------------------


def test_disable_is_the_kill_switch_and_is_audited(db: Db, engine: Engine) -> None:
    enable_jobicy(db)
    result = cli_admin.source_set_enabled(engine, key="jobicy", enabled=False, reason="kill_switch")
    assert _source(db)[0] is False
    row = _one_audit(db, "admin.source_disabled")
    assert row[0] == result.audit_id
    assert row[3:6] == ("source", JOBICY_ID, "kill_switch")
    assert row[6] == {
        "source_id": str(JOBICY_ID),
        "from_status": "enabled",
        "to_status": "disabled",
    }


def test_enabling_the_pending_jobicy_entry_fails_on_the_db_check(db: Db, engine: Engine) -> None:
    """D-001 is pending: the register entry is incomplete, so enabling must stay impossible."""
    with pytest.raises(CliAdminError, match="ck_sources_enable_complete"):
        cli_admin.source_set_enabled(engine, key="jobicy", enabled=True, reason="owner_request")
    assert _source(db)[:2] == (False, "pending")
    _no_admin_audit(db)


def test_enable_complete_entry_and_unknown_source(db: Db, engine: Engine) -> None:
    enable_jobicy(db)
    db.run("app_migrator", "UPDATE public.sources SET enabled = false WHERE key = 'jobicy'")
    cli_admin.source_set_enabled(engine, key="jobicy", enabled=True, reason="terms_reviewed")
    assert _source(db)[0] is True
    _one_audit(db, "admin.source_enabled")
    with pytest.raises(CliAdminError, match="no such source"):
        cli_admin.source_set_enabled(engine, key="nope", enabled=False, reason="kill_switch")
    with pytest.raises(CliAdminError, match="reason"):
        cli_admin.source_set_enabled(engine, key="jobicy", enabled=False, reason="Free text!")


# --- source edit: two-step host change (EP-ADM-04, SEC-ADM-04c) --------------------------------


def test_host_change_is_two_step_and_resets_the_decision(db: Db, engine: Engine) -> None:
    enable_jobicy(db)
    now = datetime(2026, 10, 13, 12, 0, tzinfo=UTC)
    req = cli_admin.source_hosts_request(
        engine, key="jobicy", allowed=["jobicy.com", "api.jobicy.com"], listing=None, now=now
    )
    assert "api.jobicy.com" in req.diff
    assert _source(db) == (True, "approved", ["jobicy.com"], ["jobicy.com"])  # nothing applied
    _one_audit(db, "admin.source_hosts_change_requested")

    with pytest.raises(CliAdminError, match="confirm token"):
        cli_admin.source_hosts_apply(
            engine,
            key="jobicy",
            allowed=["jobicy.com", "api.jobicy.com"],
            listing=None,
            token="0" * len(req.token),
            now=now,
        )
    with pytest.raises(CliAdminError, match="confirm token"):  # different list, same token
        cli_admin.source_hosts_apply(
            engine, key="jobicy", allowed=["evil.example"], listing=None, token=req.token, now=now
        )
    with pytest.raises(CliAdminError, match="confirm token"):  # expired
        cli_admin.source_hosts_apply(
            engine,
            key="jobicy",
            allowed=["jobicy.com", "api.jobicy.com"],
            listing=None,
            token=req.token,
            now=now + timedelta(minutes=11),
        )
    assert _source(db)[2] == ["jobicy.com"]

    cli_admin.source_hosts_apply(
        engine,
        key="jobicy",
        allowed=["jobicy.com", "api.jobicy.com"],
        listing=None,
        token=req.token,
        now=now + timedelta(minutes=2),
    )
    assert _source(db) == (False, "pending", ["jobicy.com", "api.jobicy.com"], ["jobicy.com"])
    row = _one_audit(db, "admin.source_hosts_changed")
    assert ":" in str(row[6]["hash_prefix"])  # type: ignore[index]


def test_host_change_token_is_bound_to_the_current_state(db: Db, engine: Engine) -> None:
    now = datetime(2026, 10, 13, 12, 0, tzinfo=UTC)
    req = cli_admin.source_hosts_request(
        engine, key="jobicy", allowed=None, listing=["jobicy.com", "www.jobicy.com"], now=now
    )
    # someone else changed the register in between: the token no longer applies
    db.run(
        "app_migrator",
        "UPDATE public.sources SET allowed_hosts = ARRAY['jobicy.com', 'x.jobicy.com'] "
        "WHERE key = 'jobicy'",
    )
    with pytest.raises(CliAdminError, match="confirm token"):
        cli_admin.source_hosts_apply(
            engine,
            key="jobicy",
            allowed=None,
            listing=["jobicy.com", "www.jobicy.com"],
            token=req.token,
            now=now,
        )
    assert _source(db)[3] == ["jobicy.com"]
    assert audit_rows(db, "admin.source_hosts_changed") == []


@pytest.mark.parametrize(
    "hosts",
    [[], ["JOBICY.com"], ["jobicy.com/x"], ["https://jobicy.com"], ["localhost"], ["a..b.com"]],
)
def test_host_change_rejects_invalid_hosts(db: Db, engine: Engine, hosts: list[str]) -> None:
    with pytest.raises(CliAdminError):
        cli_admin.source_hosts_request(
            engine, key="jobicy", allowed=hosts, listing=None, now=datetime.now(UTC)
        )
    _no_admin_audit(db)


def test_host_change_definer_revalidates_hosts(db: Db) -> None:
    """The DB function refuses a bad host even when called without the CLI validation."""
    row = db.run(
        "app_migrator",
        "SELECT o_outcome FROM public.cli_source_set_hosts('jobicy', ARRAY['jobicy.com'], "
        "ARRAY['jobicy.com'], ARRAY['Bad Host'], ARRAY['jobicy.com'])",
    )
    assert row == [("invalid",)]
    assert _source(db)[2] == ["jobicy.com"]


# --- job takedown (EP-ADM-07, SEC-DB-16) -------------------------------------------------------


def test_takedown_deletes_an_unreferenced_job_and_tombstones_it(db: Db, engine: Engine) -> None:
    job = add_job(db, source_job_id="t22a-unref")
    result = cli_admin.job_takedown(engine, job_id=job, reason="dmca_notice")
    assert result.mode == "deleted"
    assert db.run("postgres", "SELECT 1 FROM public.jobs WHERE id = :j", j=job) == []
    tomb = db.run(
        "postgres",
        "SELECT reason, canonical_url_hash FROM public.job_tombstones "
        "WHERE source_id = :s AND source_job_id = 't22a-unref'",
        s=JOBICY_ID,
    )
    assert tomb == [("dmca_notice", hashlib.sha256(b"https://jobicy.com/jobs/t22a-unref").digest())]
    row = _one_audit(db, "admin.job_taken_down")
    assert row[6] == {"job_id": str(job), "source_id": str(JOBICY_ID), "to_status": "deleted"}


def test_takedown_scrubs_and_hides_a_referenced_job(db: Db, engine: Engine) -> None:
    uid, _ = add_user(db, verified=True)
    job = add_job(db)
    save_job(db, uid, job)
    result = cli_admin.job_takedown(engine, job_id=job, reason="owner_request")
    assert result.mode == "scrubbed"
    row = db.run(
        "postgres",
        "SELECT taken_down_at IS NOT NULL, description_text, salary_min, salary_currency, "
        "locations, title FROM public.jobs WHERE id = :j",
        j=job,
    )
    assert row == [(True, None, None, None, [], "Synthetic engineer")]
    # the user's own row is untouched
    assert db.run(
        "postgres", "SELECT count(*) FROM public.job_user_states WHERE job_id = :j", j=job
    ) == [(1,)]
    assert _one_audit(db, "admin.job_taken_down")[6]["to_status"] == "scrubbed"  # type: ignore[index]
    # a second takedown is idempotent on the data and still refuses nothing
    again = cli_admin.job_takedown(engine, job_id=job, reason="owner_request")
    assert again.mode == "scrubbed"


def test_takedown_refuses_unknown_job_and_bad_reason(db: Db, engine: Engine) -> None:
    with pytest.raises(CliAdminError, match="no such job"):
        cli_admin.job_takedown(engine, job_id=uuid.uuid4(), reason="owner_request")
    job = add_job(db)
    with pytest.raises(CliAdminError, match="reason"):
        cli_admin.job_takedown(engine, job_id=job, reason="")
    _no_admin_audit(db)
    assert db.run("postgres", "SELECT count(*) FROM public.job_tombstones") == [(0,)]


def test_reingest_does_not_resurrect_a_taken_down_job(db: Db, engine: Engine) -> None:
    """Fixture ingestion (synthetic, no network) -> takedown -> re-ingest: the job stays gone."""
    fixtures = Path(__file__).resolve().parents[2] / "fixtures" / "jobicy"
    ingest_fixtures(engine, fixtures_dir=fixtures)
    jobs = db.run("postgres", "SELECT id, source_job_id FROM public.jobs ORDER BY source_job_id")
    assert jobs, "fixture ingestion produced no jobs"
    victim, victim_sjid = jobs[0]
    cli_admin.job_takedown(engine, job_id=victim, reason="owner_request")
    db.admin("UPDATE public.sources SET last_pass_at = NULL, last_status_at = NULL")
    ingest_fixtures(engine, fixtures_dir=fixtures)
    assert (
        db.run("postgres", "SELECT 1 FROM public.jobs WHERE source_job_id = :s", s=victim_sjid)
        == []
    )
    assert len(db.run("postgres", "SELECT 1 FROM public.jobs")) == len(jobs) - 1


# --- job reports (EP-ADM-05 / EP-ADM-06) --------------------------------------------------------


def test_report_list_has_no_reporter_identity_and_resolve_is_audited(
    db: Db, engine: Engine
) -> None:
    uid, _ = add_user(db, verified=True, email="reporter@example.test")
    job = add_job(db)
    rid = add_report(db, uid, job, note="looks fake\x1b[31m")
    listing = cli_admin.report_list(engine, status="open", limit=10)
    assert [r.report_id for r in listing.rows] == [rid]
    shown = listing.rows[0]
    assert str(uid) not in repr(shown)
    assert "reporter@" not in repr(shown)
    assert "\x1b" not in cli_admin.format_report(shown)  # untrusted note is escaped on print
    _one_audit(db, "admin.reports_listed")

    cli_admin.report_resolve(engine, report_id=rid, status="dismissed", reason="not_actionable")
    assert db.run("postgres", "SELECT status, resolved_at IS NOT NULL FROM public.job_reports") == [
        ("dismissed", True)
    ]
    row = _one_audit(db, "admin.report_resolved")
    assert row[6] == {"report_id": str(rid), "from_status": "open", "to_status": "dismissed"}
    with pytest.raises(CliAdminError, match="not open"):
        cli_admin.report_resolve(engine, report_id=rid, status="resolved", reason="fixed")
    with pytest.raises(CliAdminError, match="status"):
        cli_admin.report_resolve(engine, report_id=rid, status="open", reason="fixed")
    with pytest.raises(CliAdminError, match="no such report"):
        cli_admin.report_resolve(engine, report_id=uuid.uuid4(), status="resolved", reason="x")
    assert len(audit_rows(db, "admin.report_resolved")) == 1


# --- queue retry (EP-ADM-09) --------------------------------------------------------------------


def _bg(
    db: Db,
    status: str,
    *,
    job_type: str = "send_email",
    attempts: int = 5,
    dedupe: str | None = None,
) -> uuid.UUID:
    job = uuid.uuid4()
    db.run(
        "app_migrator",
        "INSERT INTO public.background_jobs (id, type, payload, status, attempts, dedupe_key, "
        "finished_at, last_error) VALUES (:i, :t, '{}'::jsonb, :s, :a, :k, "
        "CASE WHEN :s IN ('dead', 'succeeded', 'cancelled') THEN now() END, "
        "CASE WHEN :s = 'dead' THEN 'JobError:BOOM' END)",
        i=job,
        t=job_type,
        s=status,
        a=attempts,
        k=dedupe,
    )
    return job


def test_queue_retry_requeues_a_dead_job_and_the_worker_guard_still_holds(
    db: Db, engine: Engine
) -> None:
    dead = _bg(db, "dead")
    cli_admin.queue_retry(engine, job_id=dead)
    assert db.run(
        "postgres",
        "SELECT status, attempts, last_error, sealed_secret FROM public.background_jobs "
        "WHERE id = :j",
        j=dead,
    ) == [("queued", 0, None, None)]  # the secret is never restored
    row = _one_audit(db, "admin.queue_retried")
    assert row[6] == {
        "job_id": str(dead),
        "job_type": "send_email",
        "attempts": 5,
        "from_status": "dead",
        "to_status": "queued",
    }
    # the worker can claim it through the guard (claim adds exactly one attempt) ...
    claimed = db.run(
        "app_worker",
        "UPDATE public.background_jobs SET status = 'running', attempts = attempts + 1, "
        "locked_by = 'w1', locked_until = now() + interval '5 minutes' "
        "WHERE id = :j AND status = 'queued' RETURNING attempts",
        j=dead,
    )
    assert claimed == [(1,)]
    # ... but the worker itself still cannot requeue a terminal row
    other = _bg(db, "dead")
    from sqlalchemy.exc import DBAPIError

    with pytest.raises(DBAPIError, match="worker_guard"):
        db.run(
            "app_worker",
            "UPDATE public.background_jobs SET status = 'queued' WHERE id = :j",
            j=other,
        )


@pytest.mark.parametrize("status", ["queued", "succeeded", "cancelled"])
def test_queue_retry_refuses_non_dead_jobs(db: Db, engine: Engine, status: str) -> None:
    job = _bg(db, status, attempts=0)
    with pytest.raises(CliAdminError, match="not dead"):
        cli_admin.queue_retry(engine, job_id=job)
    assert db.run("postgres", "SELECT status FROM public.background_jobs WHERE id = :j", j=job) == [
        (status,)
    ]
    _no_admin_audit(db)


def test_queue_retry_unknown_and_dedupe_conflict(db: Db, engine: Engine) -> None:
    with pytest.raises(CliAdminError, match="no such job"):
        cli_admin.queue_retry(engine, job_id=uuid.uuid4())
    dead = _bg(db, "dead", dedupe="k1")
    _bg(db, "queued", attempts=0, dedupe="k1")
    with pytest.raises(CliAdminError, match="live job"):
        cli_admin.queue_retry(engine, job_id=dead)
    _no_admin_audit(db)


# --- users: suspend / unsuspend / revoke sessions -----------------------------------------------


def _user_status(db: Db, uid: uuid.UUID) -> str:
    return str(db.run("postgres", "SELECT status FROM public.users WHERE id = :u", u=uid)[0][0])


def _live_sessions(db: Db, uid: uuid.UUID) -> int:
    return int(
        db.run(
            "postgres",
            "SELECT count(*) FROM public.sessions WHERE user_id = :u AND revoked_at IS NULL",
            u=uid,
        )[0][0]
    )


def test_suspend_revokes_sessions_and_unsuspend_restores(db: Db, engine: Engine) -> None:
    uid, _ = add_user(db, verified=True, email="target@example.test")
    add_session(db, uid)
    add_session(db, uid)
    other, _ = add_user(db, verified=True)
    add_session(db, other)
    result = cli_admin.user_set_suspended(engine, email=" Target@Example.test ", suspend=True)
    assert result.count == 2
    assert _user_status(db, uid) == "suspended"
    assert _live_sessions(db, uid) == 0
    assert _live_sessions(db, other) == 1
    row = _one_audit(db, "admin.user_suspended")
    assert row[3:5] == ("user", uid)
    assert row[6] == {"count": 2, "from_status": "active", "to_status": "suspended"}
    with pytest.raises(CliAdminError, match="not active"):
        cli_admin.user_set_suspended(engine, email="target@example.test", suspend=True)
    cli_admin.user_set_suspended(engine, email="target@example.test", suspend=False)
    assert _user_status(db, uid) == "active"
    _one_audit(db, "admin.user_unsuspended")
    with pytest.raises(CliAdminError, match="not suspended"):
        cli_admin.user_set_suspended(engine, email="target@example.test", suspend=False)


def test_suspend_refuses_unknown_and_deletion_requested_users(db: Db, engine: Engine) -> None:
    with pytest.raises(CliAdminError, match="no such user"):
        cli_admin.user_set_suspended(engine, email="nobody@example.test", suspend=True)
    uid, _ = add_user(db, verified=True, email="leaving@example.test", status="deletion_requested")
    with pytest.raises(CliAdminError, match="not active"):
        cli_admin.user_set_suspended(engine, email="leaving@example.test", suspend=True)
    assert _user_status(db, uid) == "deletion_requested"
    _no_admin_audit(db)


def test_revoke_sessions(db: Db, engine: Engine) -> None:
    uid, _ = add_user(db, verified=True, email="many@example.test")
    add_session(db, uid)
    add_session(db, uid, revoked=True)
    result = cli_admin.user_revoke_sessions(engine, email="many@example.test")
    assert result.count == 1
    assert _live_sessions(db, uid) == 0
    assert _user_status(db, uid) == "active"
    row = _one_audit(db, "admin.user_sessions_revoked")
    assert row[6] == {"count": 1}
    with pytest.raises(CliAdminError, match="no such user"):
        cli_admin.user_revoke_sessions(engine, email="nobody@example.test")


# --- deletion cancel ----------------------------------------------------------------------------


def _req_status(db: Db, rid: uuid.UUID) -> str:
    return str(
        db.run("postgres", "SELECT status FROM public.deletion_requests WHERE id = :r", r=rid)[0][0]
    )


def test_cancel_a_queued_deletion_restores_the_account(db: Db, engine: Engine) -> None:
    uid, _, rid = add_deletion_request(db)
    cli_admin.deletion_cancel(engine, request_id=rid)
    assert _req_status(db, rid) == "cancelled"
    assert _user_status(db, uid) == "active"
    assert db.run(
        "postgres",
        "SELECT status, finished_at IS NOT NULL FROM public.background_jobs "
        "WHERE type = 'delete_account'",
    ) == [("cancelled", True)]
    row = _one_audit(db, "admin.deletion_cancelled")
    assert row[3:5] == ("deletion_request", rid)
    assert row[6] == {
        "deletion_request_id": str(rid),
        "from_status": "queued",
        "to_status": "cancelled",
        "count": 1,
    }
    # the purge can no longer claim it
    out = db.run("app_worker", "SELECT outcome FROM public.delete_user(:r)", r=rid)
    assert out == [("not_eligible",)]
    assert _user_status(db, uid) == "active"


@pytest.mark.parametrize("status", ["completed", "cancelled", "purging"])
def test_cancel_refuses_requests_that_are_not_queued(db: Db, engine: Engine, status: str) -> None:
    _uid, _, rid = add_deletion_request(db, status=status)
    with pytest.raises(CliAdminError, match="not queued"):
        cli_admin.deletion_cancel(engine, request_id=rid)
    assert _req_status(db, rid) == status
    with pytest.raises(CliAdminError, match="no such deletion request"):
        cli_admin.deletion_cancel(engine, request_id=uuid.uuid4())
    _no_admin_audit(db)


# --- deletion ledger replay (restore runbook) ---------------------------------------------------


def _ledger(path: Path, *entries: dict[str, str]) -> Path:
    path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    return path


def _entry(principal: uuid.UUID, rid: uuid.UUID | None = None) -> dict[str, str]:
    entry = {
        "audit_principal_hash": hashlib.sha256(str(principal).encode()).hexdigest(),
        "completed_at": "2026-10-12T12:00:00+00:00",
    }
    if rid is not None:
        entry["deletion_request_id"] = str(rid)
    return entry


def _gone(db: Db, uid: uuid.UUID) -> None:
    for name, entry in USER_OWNED.items():
        column = entry.owner_column or "user_id"
        left = db.run("postgres", f"SELECT count(*) FROM {name} WHERE {column} = :u", u=uid)
        assert left == [(0,)], name


def test_replay_redeletes_restored_users_and_is_idempotent(
    db: Db, engine: Engine, tmp_path: Path
) -> None:
    # "restored" state: a user with data and an open request, plus an untouched bystander
    uid, principal, rid = add_deletion_request(db, user_status="active")
    job = add_job(db)
    save_job(db, uid, job)
    add_session(db, uid)
    bystander, _ = add_user(db, verified=True)
    ledger = _ledger(tmp_path / "ledger.jsonl", _entry(principal, rid))

    report = cli_admin.deletion_replay(engine, path=ledger)
    assert (report.deleted, report.absent, report.skipped_cancelled) == (1, 0, 0)
    _gone(db, uid)
    assert _user_status(db, bystander) == "active"
    assert _req_status(db, rid) == "completed"
    assert db.run(
        "postgres", "SELECT status FROM public.background_jobs WHERE type = 'delete_account'"
    ) == [("cancelled",)]
    deleted = audit_rows(db, "privacy.user_deleted")
    assert len(deleted) == 1
    assert deleted[0][1:3] == ("system", "admin")
    assert set(deleted[0][6]) == AUDIT_DETAILS["privacy.user_deleted"]  # type: ignore[arg-type]
    summary = _one_audit(db, "admin.deletion_ledger_replayed")
    assert summary[6] == {"count": 1}

    again = cli_admin.deletion_replay(engine, path=ledger)  # idempotent
    assert (again.deleted, again.absent, again.skipped_cancelled) == (0, 1, 0)
    assert len(audit_rows(db, "privacy.user_deleted")) == 1


def test_replay_skips_requests_cancelled_in_the_restored_database(
    db: Db, engine: Engine, tmp_path: Path
) -> None:
    uid, principal, rid = add_deletion_request(db, status="cancelled", user_status="active")
    ledger = _ledger(tmp_path / "ledger.jsonl", _entry(principal, rid))
    report = cli_admin.deletion_replay(engine, path=ledger)
    assert (report.deleted, report.absent, report.skipped_cancelled) == (0, 0, 1)
    assert _user_status(db, uid) == "active"
    assert audit_rows(db, "privacy.user_deleted") == []


def test_replay_entry_without_request_id_still_deletes(
    db: Db, engine: Engine, tmp_path: Path
) -> None:
    """T21 ledger lines (before the request id was recorded) carry only the principal hash."""
    uid, principal = add_user(db, verified=True)
    report = cli_admin.deletion_replay(
        engine, path=_ledger(tmp_path / "l.jsonl", _entry(principal))
    )
    assert report.deleted == 1
    _gone(db, uid)


@pytest.mark.parametrize(
    "line",
    [
        "not json",
        json.dumps({"audit_principal_hash": "ab", "completed_at": "2026-10-12T00:00:00+00:00"}),
        json.dumps({"audit_principal_hash": "00" * 32}),
        json.dumps(
            {
                "audit_principal_hash": "00" * 32,
                "completed_at": "2026-10-12T00:00:00+00:00",
                "email": "x@example.test",
            }
        ),
        json.dumps(
            {
                "audit_principal_hash": "00" * 32,
                "completed_at": "2026-10-12T00:00:00+00:00",
                "deletion_request_id": "nope",
            }
        ),
    ],
)
def test_replay_refuses_a_malformed_ledger_and_applies_nothing(
    db: Db, engine: Engine, tmp_path: Path, line: str
) -> None:
    uid, principal = add_user(db, verified=True)
    path = tmp_path / "ledger.jsonl"
    path.write_text(json.dumps(_entry(principal)) + "\n" + line + "\n", encoding="utf-8")
    with pytest.raises(CliAdminError, match="line 2"):
        cli_admin.deletion_replay(engine, path=path)
    assert _user_status(db, uid) == "active"
    assert audit_rows(db, "privacy.user_deleted") == []


def test_replay_refuses_a_user_with_a_running_job(db: Db, engine: Engine, tmp_path: Path) -> None:
    uid, principal = add_user(db, verified=True)
    db.run(
        "app_migrator",
        "INSERT INTO public.background_jobs (id, type, payload, status, attempts, locked_by, "
        "locked_until, claimed_at) VALUES (gen_random_uuid(), 'send_email', CAST(:p AS jsonb), "
        "'running', 1, 'w1', now() + interval '5 minutes', now())",
        p=json.dumps({"user_id": str(uid)}),
    )
    report = cli_admin.deletion_replay(
        engine, path=_ledger(tmp_path / "l.jsonl", _entry(principal))
    )
    assert report.busy == 1
    assert report.deleted == 0
    assert _user_status(db, uid) == "active"


def test_ledger_entries_written_by_the_worker_carry_the_request_id(tmp_path: Path) -> None:
    from app.privacy.ledger import FileLedger

    rid = uuid.uuid4()
    path = tmp_path / "ledger.jsonl"
    FileLedger(path).append(b"\x02" * 32, datetime(2026, 10, 13, tzinfo=UTC), rid)
    entries = cli_admin.parse_ledger(path)
    assert [(e.principal_hash, e.request_id) for e in entries] == [(b"\x02" * 32, rid)]


def test_replay_delete_order_covers_every_user_owned_table() -> None:
    """``cli_deletion_replay`` must delete the same tables as ``delete_user`` (6.3 step 5)."""
    import importlib

    admin_ops = importlib.import_module("migrations.versions.0008_admin_ops")
    privacy = importlib.import_module("migrations.versions.0007_privacy")
    assert admin_ops.REPLAY_DELETE_ORDER == privacy.DELETE_ORDER
    assert {f"public.{t}" for t in admin_ops.REPLAY_DELETE_ORDER} | {"public.users"} == set(
        USER_OWNED
    )
