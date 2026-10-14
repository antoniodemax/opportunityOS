"""RG5 review fixes on the owner-CLI path (migration 0009_rg5_fixes).

- ``source status`` (FR-ADM-1.1, NFR-OPS-3) and ``queue list`` (NFR-REL-3.2): read-only, through
  ``admin_owner`` definers executable by ``app_migrator`` only, audited as admin reads
  (SECURITY "admin reads"; ``audit_append_cli`` allowlists ``admin.*``), never a payload or a
  sealed secret;
- deleting a user removes the registration invites bound to that user's email (``delete_user``
  and the ledger replay both delete the ``users`` row; the 0009 trigger scrubs the invites);
- the ``system`` audit chain verifies after interleaved CLI and purge appends.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from app import cli, cli_admin
from app.audit import verify_chain
from app.cli_admin import AUDIT_DETAILS, CLI_DEFINERS, CliAdminError
from sqlalchemy import Engine
from sqlalchemy.exc import ProgrammingError

from tests.integration.cli_admin.conftest import add_job, add_report, audit_rows
from tests.integration.conftest import Db, add_user
from tests.integration.ingest.helpers import (
    TWO_PAGES,
    FakeClock,
    Scripted,
    enable_jobicy,
    ingestor,
)

NEW_READ_DEFINERS = (
    "public.cli_source_status()",
    "public.cli_queue_list(text, integer)",
)


# --- source status (EP-ADM-01 equivalent) ------------------------------------------------------


def test_source_status_shows_health_and_the_last_run_after_an_outage(
    db: Db, engine: Engine
) -> None:
    enable_jobicy(db)
    clock = FakeClock()
    ingestor(db, Scripted(TWO_PAGES), clock).run_due()
    success_at = clock.now
    clock.advance(hours=2)
    ingestor(db, Scripted(("synthetic_500_server_error.json",)), clock).run_due()

    listing = cli_admin.source_status(engine)
    (row,) = [r for r in listing.rows if r.key == "jobicy"]
    assert row.enabled is True
    assert row.owner_decision == "approved"
    assert row.last_success_at == success_at
    assert row.last_error_at == clock.now
    assert row.consecutive_failures == 1
    assert (row.run_status, row.run_outcome) == ("failed", "failed")
    assert row.items_fetched == 0
    line = cli_admin.format_source_status(row)
    assert "jobicy" in line
    assert "failures=1" in line
    assert "last_run=failed/failed" in line
    (event,) = audit_rows(db, "admin.sources_listed")
    assert event[0] == listing.audit_id
    assert event[1:3] == ("system", "admin")
    assert event[6] == {"count": len(listing.rows)}
    assert set(event[6]) == AUDIT_DETAILS["admin.sources_listed"]


def test_source_status_of_a_never_run_source_has_no_last_run(db: Db, engine: Engine) -> None:
    listing = cli_admin.source_status(engine)
    (row,) = [r for r in listing.rows if r.key == "jobicy"]
    assert (row.enabled, row.owner_decision) == (False, "pending")
    assert row.run_status is None
    assert row.last_success_at is None
    assert "last_run=none" in cli_admin.format_source_status(row)


# --- queue list (EP-ADM-08 equivalent) ----------------------------------------------------------


def _bg_job(db: Db, *, status: str, error: str | None = None, secret: bool = False) -> uuid.UUID:
    """A send_email job with a user payload, inserted in its final state as app_migrator (the
    worker guard refuses a direct queued -> dead transition)."""
    job = uuid.uuid4()
    db.run(
        "app_migrator",
        "INSERT INTO public.background_jobs (id, type, payload, sealed_secret, status, attempts, "
        "finished_at, last_error) VALUES (:i, 'send_email', CAST(:p AS jsonb), :s, :st, :a, "
        "CASE WHEN :st = 'dead' THEN now() END, :e)",
        i=job,
        p=json.dumps({"template": "verify_email", "user_id": str(uuid.uuid4())}),
        s=b"\x01sealed-placeholder" if secret else None,
        st=status,
        a=5 if status == "dead" else 0,
        e=error,
    )
    return job


def test_queue_list_shows_dead_jobs_without_payload_or_secret(db: Db, engine: Engine) -> None:
    dead = _bg_job(db, status="dead", error="SmtpError:SMTP_TIMEOUT")
    queued = _bg_job(db, status="queued", secret=True)
    listing = cli_admin.queue_list(engine, status="dead", limit=50)
    assert [r.job_id for r in listing.rows] == [dead]
    (row,) = listing.rows
    assert (row.job_type, row.status, row.attempts, row.last_error) == (
        "send_email",
        "dead",
        5,
        "SmtpError:SMTP_TIMEOUT",
    )
    assert set(vars(row)) == {
        "job_id",
        "job_type",
        "status",
        "attempts",
        "max_attempts",
        "last_error",
        "run_at",
    }
    line = cli_admin.format_queue_row(row)
    assert "template" not in line
    assert "user_id" not in line
    assert "sealed" not in line
    (event,) = audit_rows(db, "admin.queue_listed")
    assert event[0] == listing.audit_id
    assert event[6] == {"count": 1}
    queued_rows = cli_admin.queue_list(engine, status="queued", limit=50).rows
    assert [r.job_id for r in queued_rows] == [queued]


def test_queue_list_validates_status_and_limit(db: Db, engine: Engine) -> None:
    for status in ("succeeded", "cancelled", "DEAD", ""):
        with pytest.raises(CliAdminError, match="--status"):
            cli_admin.queue_list(engine, status=status, limit=10)
    for limit in (0, 501):
        with pytest.raises(CliAdminError, match="--limit"):
            cli_admin.queue_list(engine, status="dead", limit=limit)
    assert audit_rows(db, "admin.queue_listed") == []
    for _ in range(3):
        _bg_job(db, status="dead", error="X:Y")
    assert len(cli_admin.queue_list(engine, status="dead", limit=2).rows) == 2


@pytest.mark.sec("SEC-DB-14")
@pytest.mark.parametrize("role", ["app_api", "app_worker"])
def test_new_read_definers_are_cli_only(db: Db, role: str) -> None:
    assert set(NEW_READ_DEFINERS) <= set(CLI_DEFINERS)
    for signature in NEW_READ_DEFINERS:
        rows = db.run(
            "postgres",
            "SELECT has_function_privilege(:r, CAST(:f AS regprocedure), 'EXECUTE'), "
            "has_function_privilege('app_migrator', CAST(:f AS regprocedure), 'EXECUTE'), "
            "p.prosecdef, pg_get_userbyid(p.proowner), p.proconfig "
            "FROM pg_proc p WHERE p.oid = CAST(:f AS regprocedure)",
            r=role,
            f=signature,
        )
        assert rows == [(False, True, True, "admin_owner", ["search_path=pg_catalog, pg_temp"])]
    with pytest.raises(ProgrammingError, match="permission denied"):
        db.run(role, "SELECT * FROM public.cli_queue_list('dead', 10)")


def test_main_source_status_and_queue_list(db: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    import io

    _bg_job(db, status="dead", error="SmtpError:SMTP_TIMEOUT")
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", db.url("app_migrator"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for argv, needle in (
        (["source", "status"], "jobicy"),
        (["queue", "list", "--status", "dead", "--limit", "5"], "SmtpError:SMTP_TIMEOUT"),
        (["queue", "list"], "SmtpError:SMTP_TIMEOUT"),  # default --status dead
    ):
        out, err = io.StringIO(), io.StringIO()
        monkeypatch.setattr(cli.sys, "stdout", out)
        monkeypatch.setattr(cli.sys, "stderr", err)
        monkeypatch.setattr(cli.sys, "stdin", io.StringIO(""))  # read-only: no confirmation
        assert cli.main(argv) == 0, err.getvalue()
        assert needle in out.getvalue()
        assert "audit event:" in out.getvalue()
        assert "postgresql" not in out.getvalue() + err.getvalue()


# --- invites are scrubbed with the user (RG5 L) -------------------------------------------------


def _invite(db: Db, email: str | None, *, consumed: bool) -> uuid.UUID:
    iid = uuid.uuid4()
    db.run(
        "app_migrator",
        "INSERT INTO public.registration_invites (id, code_hash, email_normalized, "
        "created_by_principal, expires_at, consumed_at) VALUES (:i, :h, :e, :p, "
        "now() + interval '7 days', CASE WHEN :c THEN now() END)",
        i=iid,
        h=secrets.token_bytes(32),
        e=email,
        p=uuid.uuid4(),
        c=consumed,
    )
    return iid


def _invites(db: Db) -> set[uuid.UUID]:
    return {r[0] for r in db.run("postgres", "SELECT id FROM public.registration_invites")}


def _queued_request(db: Db, principal: uuid.UUID) -> uuid.UUID:
    rid = uuid.uuid4()
    db.run(
        "app_migrator",
        "INSERT INTO public.deletion_requests (id, user_audit_principal, requested_at, status, "
        "status_token_hash) VALUES (:i, :p, now() - interval '2 hours', 'queued', :h)",
        i=rid,
        p=principal,
        h=secrets.token_bytes(32),
    )
    return rid


def test_delete_user_removes_the_users_invites_only(db: Db) -> None:
    uid, principal = add_user(
        db, email="gone@example.test", verified=True, status="deletion_requested"
    )
    mine = _invite(db, "gone@example.test", consumed=True)
    mine_unused = _invite(db, "gone@example.test", consumed=False)
    other = _invite(db, "stay@example.test", consumed=True)
    open_invite = _invite(db, None, consumed=False)
    rid = _queued_request(db, principal)
    rows = db.run("app_worker", "SELECT outcome FROM public.delete_user(:r)", r=rid)
    assert rows == [("completed",)]
    left = _invites(db)
    assert mine not in left
    assert mine_unused not in left
    assert {other, open_invite} <= left
    assert db.run(
        "postgres",
        "SELECT count(*) FROM public.registration_invites WHERE email_normalized = :e",
        e="gone@example.test",
    ) == [(0,)]
    assert db.run("postgres", "SELECT count(*) FROM public.users WHERE id = :u", u=uid) == [(0,)]


def test_ledger_replay_also_removes_the_invites(db: Db, engine: Engine, tmp_path: Path) -> None:
    _uid, principal = add_user(db, email="replayed@example.test", verified=True)
    mine = _invite(db, "replayed@example.test", consumed=True)
    other = _invite(db, "kept@example.test", consumed=True)
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(
        json.dumps(
            {
                "audit_principal_hash": hashlib.sha256(str(principal).encode()).hexdigest(),
                "completed_at": datetime(2026, 10, 13, tzinfo=UTC).isoformat(),
            }
        )
        + "\n"
    )
    report = cli_admin.deletion_replay(engine, path=ledger)
    assert report.deleted == 1
    left = _invites(db)
    assert mine not in left
    assert other in left


def test_purge_owner_invite_grant_is_minimal(db: Db) -> None:
    rows = db.run(
        "postgres",
        "SELECT privilege_type FROM information_schema.role_table_grants "
        "WHERE grantee = 'purge_owner' AND table_name = 'registration_invites'",
    )
    assert rows == [("DELETE",)]
    cols = db.run(
        "postgres",
        "SELECT privilege_type, column_name FROM information_schema.column_privileges "
        "WHERE grantee = 'purge_owner' AND table_name = 'registration_invites' "
        "AND privilege_type <> 'DELETE' ORDER BY 1, 2",
    )
    assert cols == [("SELECT", "email_normalized")]


# --- the system chain verifies after interleaved CLI and purge appends (RG5 test gap) -----------


def test_system_chain_verifies_after_interleaved_cli_and_purge_appends(
    db: Db, engine: Engine
) -> None:
    enable_jobicy(db)
    _u1, p1 = add_user(db, verified=True, status="deletion_requested")
    _u2, p2 = add_user(db, verified=True, status="deletion_requested")
    r1, r2 = _queued_request(db, p1), _queued_request(db, p2)
    reporter, _ = add_user(db, verified=True)
    add_report(db, reporter, add_job(db))
    suspended, _ = add_user(db, verified=True, email="susp@example.test")
    del suspended

    cli_admin.source_set_enabled(engine, key="jobicy", enabled=False, reason="kill_switch")
    assert db.run("app_worker", "SELECT outcome FROM public.delete_user(:r)", r=r1) == [
        ("completed",)
    ]
    cli_admin.user_set_suspended(engine, email="susp@example.test", suspend=True)
    cli_admin.report_list(engine, status="open", limit=10)
    assert db.run("app_worker", "SELECT outcome FROM public.delete_user(:r)", r=r2) == [
        ("completed",)
    ]
    cli_admin.source_status(engine)
    cli_admin.queue_list(engine, status="dead", limit=10)

    actions = [
        r[0]
        for r in db.run(
            "postgres", "SELECT action FROM public.audit_events WHERE scope = 'system' ORDER BY seq"
        )
    ]
    assert actions == [
        "admin.source_disabled",
        "privacy.user_deleted",
        "admin.user_suspended",
        "admin.reports_listed",
        "privacy.user_deleted",
        "admin.sources_listed",
        "admin.queue_listed",
    ]
    for role in ("app_api", "app_worker"):
        with db.conn(role) as conn:
            result = verify_chain(conn, "system")
            assert result.ok, result
            assert result.checked == len(actions)
