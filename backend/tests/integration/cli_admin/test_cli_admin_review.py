"""P1-T22A security-review fixes (M-1, L-1, L-2, L-4, L-5, L-7, I-4).

- M-1: ledger replay confirms with entry/principal counts after validation; a mid-run failure
  reports "partially applied" with partial counts, exits 3 and still writes the summary event.
- L-1: tombstones are authoritative in the database: an ingestion insert racing a takedown is
  refused by ``jobs_tombstone_guard`` and handled by ingestion as ``tombstoned`` (two
  connections).
- L-2: a requeued dead job has no stale lease/finish columns and the real queue service claims
  and completes it.
- L-4: replay refuses an entry whose request id names a different principal (``mismatch``).
- L-5: ``delete_account`` for a cancelled or completed request finishes instead of retrying.
- L-7: takedown references through ``match_results``/``job_reports`` only; atomicity of the
  definer change and its audit event.
- I-4: an untrusted note is escaped exactly once.
"""

from __future__ import annotations

import hashlib
import io
import json
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from app import cli, cli_admin
from app.cli_admin import CliAdminError
from app.email.outbox import OutboxSender
from app.jobs.upsert import SourceRules, upsert_normalized
from app.platform.db import transaction
from app.queue import service as queue
from app.sources.ingest import Ingestor
from app.sources.jobicy.adapter import JobicyAdapter
from app.worker.handlers import build_handlers
from app.worker.loop import Worker
from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError

from tests.integration.cli_admin.conftest import (
    JOBICY_ID,
    add_deletion_request,
    add_job,
    add_report,
    as_user,
    audit_rows,
)
from tests.integration.conftest import Db, add_user
from tests.unit.sources.jobicy.helpers import items

pytestmark = pytest.mark.sec("SEC-ADM-05")

NOW = datetime(2026, 10, 13, 12, 0, tzinfo=UTC)
RULES = SourceRules(JOBICY_ID, frozenset({"jobicy.com"}), "full")


def _entry(principal: uuid.UUID, rid: uuid.UUID | None = None) -> str:
    entry = {
        "audit_principal_hash": hashlib.sha256(str(principal).encode()).hexdigest(),
        "completed_at": "2026-10-12T12:00:00+00:00",
    }
    if rid is not None:
        entry["deletion_request_id"] = str(rid)
    return json.dumps(entry)


def _ledger(path: Path, *lines: str) -> Path:
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    return path


def _user_exists(db: Db, uid: uuid.UUID) -> bool:
    return bool(db.run("postgres", "SELECT count(*) FROM public.users WHERE id = :u", u=uid)[0][0])


def _run_main(argv: list[str], monkeypatch: pytest.MonkeyPatch) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(cli.sys, "stdout", out)
    monkeypatch.setattr(cli.sys, "stderr", err)
    return cli.main(argv), out.getvalue(), err.getvalue()


# --- M-1 ----------------------------------------------------------------------------------------


def test_replay_confirmation_shows_entry_and_present_counts(
    db: Db, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _uid, principal = add_user(db, verified=True)
    _gone_uid, gone = uuid.uuid4(), uuid.uuid4()  # a principal that no longer exists
    path = _ledger(tmp_path / "l.jsonl", _entry(principal), _entry(gone))
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", db.url("app_migrator"))
    prompts: list[str] = []
    tty = io.StringIO()
    tty.isatty = lambda: True  # type: ignore[method-assign]
    monkeypatch.setattr(cli.sys, "stdin", tty)

    def answer(prompt: str = "") -> str:
        prompts.append(prompt)
        return "no"

    monkeypatch.setattr("builtins.input", answer)
    code, _out, err = _run_main(["deletion", "replay-ledger", "--file", str(path)], monkeypatch)
    assert code == 2
    assert "not confirmed" in err
    assert len(prompts) == 1
    assert "2 entries" in prompts[0]
    assert "1 principals present" in prompts[0]
    assert _user_exists(db, _uid)
    assert audit_rows(db, "admin.deletion_ledger_replayed") == []


def test_replay_validates_the_file_before_asking(
    db: Db, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = _ledger(tmp_path / "l.jsonl", "not json")
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", db.url("app_migrator"))
    monkeypatch.setattr("builtins.input", lambda _p="": pytest.fail("asked before validating"))
    code, _out, err = _run_main(
        ["deletion", "replay-ledger", "--file", str(path), "--yes"], monkeypatch
    )
    assert code == 2
    assert "line 1" in err


def test_replay_failure_mid_run_reports_partial_counts_and_writes_the_summary(
    db: Db, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    first, p1 = add_user(db, verified=True)
    second, p2 = add_user(db, verified=True)
    path = _ledger(tmp_path / "l.jsonl", _entry(p1), _entry(p2))
    real = cli_admin._replay_entry
    calls = {"n": 0}

    def flaky(conn: Any, entry: cli_admin.LedgerEntry) -> str:
        calls["n"] += 1
        if calls["n"] == 2:
            raise OperationalError("SELECT 1", {}, Exception("connection lost"))
        return real(conn, entry)

    monkeypatch.setattr(cli_admin, "_replay_entry", flaky)
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", db.url("app_migrator"))
    code, out, err = _run_main(
        ["deletion", "replay-ledger", "--file", str(path), "--yes"], monkeypatch
    )
    assert code == 3
    assert "partially applied" in err
    assert "deleted=1" in out
    assert not _user_exists(db, first)
    assert _user_exists(db, second)
    (summary,) = audit_rows(db, "admin.deletion_ledger_replayed")
    assert summary[6] == {"count": 1}


# --- L-1 ----------------------------------------------------------------------------------------


def test_takedown_racing_an_ingestion_insert_is_not_resurrected(db: Db) -> None:
    """Connection A takes the job down (uncommitted); connection B (ingestion, app_worker) has
    already passed the tombstone pre-check and blocks on the unique key; A commits; B's insert
    is refused by ``jobs_tombstone_guard`` and ingestion reports ``tombstoned``."""
    item = items("synthetic_page1_normal.json")[0]
    job = JobicyAdapter().normalize(item, fetched_at=NOW)
    worker_factory = db.factory("app_worker")
    with transaction(worker_factory) as session:
        assert upsert_normalized(session, RULES, job, now=NOW) == "inserted"
    (job_id,) = db.run(
        "postgres", "SELECT id FROM public.jobs WHERE source_job_id = :s", s=job.source_job_id
    )[0]

    result: dict[str, object] = {}

    def ingest() -> None:
        claim: Any = type("Claim", (), {"rules": RULES})()
        with transaction(worker_factory) as session:
            result["outcome"] = Ingestor._upsert(session, claim, job, NOW)

    with db.conn("app_migrator") as conn:
        tx = conn.begin()
        row = conn.execute(
            text("SELECT o_mode FROM public.cli_job_takedown(:j, 'owner_request')"), {"j": job_id}
        ).one()
        assert row[0] == "deleted"
        thread = threading.Thread(target=ingest)
        thread.start()
        time.sleep(1.0)
        assert thread.is_alive(), "ingestion should wait on the takedown's uncommitted delete"
        tx.commit()
        thread.join(timeout=30)
    assert not thread.is_alive()
    assert result["outcome"] == ("tombstoned", "")
    assert (
        db.run(
            "postgres", "SELECT 1 FROM public.jobs WHERE source_job_id = :s", s=job.source_job_id
        )
        == []
    )


def test_a_direct_insert_of_a_tombstoned_job_is_refused(db: Db, engine: Engine) -> None:
    job = add_job(db, source_job_id="t22a-direct")
    cli_admin.job_takedown(engine, job_id=job, reason="owner_request")
    from sqlalchemy.exc import DBAPIError

    with pytest.raises(DBAPIError) as info:
        add_job(db, source_job_id="t22a-direct")
    assert getattr(info.value.orig, "sqlstate", None) == "OS409"


# --- L-2 ----------------------------------------------------------------------------------------


def test_requeued_job_is_clean_and_the_real_queue_claims_and_completes_it(
    db: Db, engine: Engine
) -> None:
    job = uuid.uuid4()
    db.run(
        "app_migrator",
        "INSERT INTO public.background_jobs (id, type, payload, status, attempts, locked_by, "
        "locked_until, claimed_at, finished_at, last_error) VALUES (:i, 'send_email', "
        "'{}'::jsonb, 'dead', 5, 'w-old', now(), now() - interval '1 hour', now(), "
        "'JobError:BOOM')",
        i=job,
    )
    cli_admin.queue_retry(engine, job_id=job)
    assert db.run(
        "postgres",
        "SELECT status, attempts, locked_by, locked_until, claimed_at, finished_at, last_error "
        "FROM public.background_jobs WHERE id = :j",
        j=job,
    ) == [("queued", 0, None, None, None, None, None)]
    factory = db.factory("app_worker")
    with transaction(factory) as session:
        (claimed,) = queue.claim(session, "w-new")
    assert claimed.id == job
    assert claimed.attempts == 1
    with transaction(factory) as session:
        queue.complete(session, claimed, "w-new")
    assert db.run(
        "postgres",
        "SELECT status, finished_at IS NOT NULL, locked_by FROM public.background_jobs "
        "WHERE id = :j",
        j=job,
    ) == [("succeeded", True, "w-new")]


# --- L-4 ----------------------------------------------------------------------------------------


def test_replay_refuses_an_entry_whose_request_names_another_principal(
    db: Db, engine: Engine, tmp_path: Path
) -> None:
    _victim_uid, victim = add_user(db, verified=True)
    _other_uid, _other, rid = add_deletion_request(db, user_status="active")
    path = _ledger(tmp_path / "l.jsonl", _entry(victim, rid))  # request id of someone else
    report = cli_admin.deletion_replay(engine, path=path)
    assert (report.deleted, report.mismatch) == (0, 1)
    assert _user_exists(db, _victim_uid)
    assert _user_exists(db, _other_uid)


# --- L-5 ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["cancelled", "completed"])
def test_delete_account_job_for_a_closed_request_finishes_instead_of_retrying(
    db: Db, tmp_path: Path, status: str
) -> None:
    uid, _principal, rid = add_deletion_request(db, status=status, user_status="active")
    db.run(
        "app_migrator",
        "UPDATE public.background_jobs SET run_at = now() WHERE type = 'delete_account'",
    )
    handlers = build_handlers(
        private_key="",
        sender=OutboxSender("test"),
        base_url="https://app.test",
        ledger_path=tmp_path / "ledger.jsonl",
    )
    Worker(db.factory("app_worker"), handlers, maintenance_interval=None).run_once()
    assert db.run(
        "postgres",
        "SELECT status, attempts FROM public.background_jobs WHERE type = 'delete_account'",
    ) == [("succeeded", 1)]
    assert _user_exists(db, uid)
    assert not (tmp_path / "ledger.jsonl").exists()
    assert db.run(
        "postgres", "SELECT status FROM public.deletion_requests WHERE id = :r", r=rid
    ) == [(status,)]


def test_deletion_request_state_is_worker_only(db: Db) -> None:
    for role in ("app_api", "app_migrator"):
        from sqlalchemy.exc import ProgrammingError

        with pytest.raises(ProgrammingError, match="permission denied"):
            db.run(role, "SELECT public.deletion_request_state(gen_random_uuid())")
    assert db.run("app_worker", "SELECT public.deletion_request_state(gen_random_uuid())") == [
        (None,)
    ]


# --- L-7 ----------------------------------------------------------------------------------------


def test_takedown_scrubs_when_only_a_match_result_references_the_job(
    db: Db, engine: Engine
) -> None:
    uid, _ = add_user(db, verified=True)
    job = add_job(db)
    as_user(
        db,
        uid,
        "INSERT INTO public.match_results (user_id, job_id, algo_version, profile_revision, "
        "job_raw_hash) VALUES (:u, :j, 'fit-1', 0, :h)",
        u=uid,
        j=job,
        h=b"\x00" * 32,
    )
    assert cli_admin.job_takedown(engine, job_id=job, reason="owner_request").mode == "scrubbed"
    assert db.run(
        "postgres", "SELECT count(*) FROM public.match_results WHERE job_id = :j", j=job
    ) == [(1,)]


def test_takedown_scrubs_when_only_a_report_references_the_job(db: Db, engine: Engine) -> None:
    uid, _ = add_user(db, verified=True)
    job = add_job(db)
    add_report(db, uid, job)
    assert cli_admin.job_takedown(engine, job_id=job, reason="owner_request").mode == "scrubbed"
    assert db.run("postgres", "SELECT count(*) FROM public.job_reports") == [(1,)]


def test_definer_change_rolls_back_when_the_audit_append_fails(
    db: Db, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    uid, _ = add_user(db, verified=True, email="atomic@example.test")
    job = add_job(db)

    def broken(*_a: object, **_k: object) -> uuid.UUID:
        raise RuntimeError("audit append failed")

    monkeypatch.setattr(cli_admin, "_audit", broken)
    with pytest.raises(RuntimeError):
        cli_admin.user_set_suspended(engine, email="atomic@example.test", suspend=True)
    with pytest.raises(RuntimeError):
        cli_admin.job_takedown(engine, job_id=job, reason="owner_request")
    assert db.run("postgres", "SELECT status FROM public.users WHERE id = :u", u=uid) == [
        ("active",)
    ]
    assert db.run("postgres", "SELECT 1 FROM public.jobs WHERE id = :j", j=job) == [(1,)]
    assert db.run("postgres", "SELECT count(*) FROM public.job_tombstones") == [(0,)]


def test_enable_refused_by_the_check_writes_no_audit_row_via_main(
    db: Db, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MIGRATOR_DATABASE_URL", db.url("app_migrator"))
    code, _out, err = _run_main(
        ["source", "enable", "--source", "jobicy", "--reason", "owner_request", "--yes"],
        monkeypatch,
    )
    assert code == 2
    assert "ck_sources_enable_complete" in err
    assert db.run("postgres", "SELECT count(*) FROM public.audit_events") == [(0,)]


# --- I-4 ----------------------------------------------------------------------------------------


def test_untrusted_note_is_escaped_once() -> None:
    row = cli_admin.ReportRow(uuid.uuid4(), uuid.uuid4(), "spam", "open", NOW, None, "a\x1bb\\c")
    shown = cli_admin.format_report(row)
    assert "\x1b" not in shown
    assert "a\\x1bb\\\\c" in shown  # one level of escaping, no repr() on top
    with pytest.raises(CliAdminError):
        cli_admin.reason_code("")
