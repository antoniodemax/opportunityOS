"""Worker loop against Postgres (P1-T07 acceptance 2, 3, 5; NFR-REL-3; SEC-LOG-06)."""

from __future__ import annotations

import io
import logging
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter
from pathlib import Path

import pytest
from app.platform.db import transaction
from app.platform.logging import JsonFormatter
from app.platform.migrate import BACKEND_DIR
from app.queue import enqueue
from app.worker.handlers import HANDLERS, JobContext
from app.worker.loop import Worker
from sqlalchemy import text

from tests.integration.conftest import Db

MARKER = "victim.marker@example.invalid tok_MARKER_0123456789"


def _enqueue_many(db: Db, job_type: str, n: int) -> list[uuid.UUID]:
    api = db.factory("app_api")
    ids = []
    with transaction(api) as s:
        for i in range(n):
            ids.append(enqueue(s, job_type, {"i": i}))
    return ids


def _statuses(db: Db) -> Counter[str]:
    return Counter(r[0] for r in db.run("app_worker", "SELECT status FROM public.background_jobs"))


def test_concurrent_workers_run_each_job_exactly_once(db: Db) -> None:
    ids = _enqueue_many(db, "probe", 60)
    seen: list[uuid.UUID] = []
    lock = threading.Lock()

    def probe(ctx: JobContext) -> None:
        time.sleep(0.005)
        with lock:
            seen.append(ctx.job.id)

    workers = [
        Worker(db.factory("app_worker"), {"probe": probe}, worker_id=f"w{i}", batch_size=3)
        for i in range(6)
    ]
    errors: list[BaseException] = []

    def run(w: Worker) -> None:
        try:
            w.run_once()
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(w,)) for w in workers]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    assert errors == []
    assert sorted(seen) == sorted(ids)  # every job ran, and exactly once
    assert len(set(seen)) == len(seen)
    assert _statuses(db) == Counter({"succeeded": 60})
    assert db.run("app_worker", "SELECT max(attempts) FROM public.background_jobs") == [(1,)]


def test_handler_failure_is_recorded_without_message_text(
    db: Db, caplog: pytest.LogCaptureFixture
) -> None:
    (job_id,) = _enqueue_many(db, "explode", 1)

    def explode(ctx: JobContext) -> None:
        ctx.session.execute(text("SELECT 1"))
        raise ValueError(MARKER)

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.addHandler(handler)
    old_level = root.level
    root.setLevel(logging.DEBUG)
    try:
        assert Worker(db.factory("app_worker"), {"explode": explode}).run_once() == 1
    finally:
        root.removeHandler(handler)
        root.setLevel(old_level)
    row = db.run(
        "app_worker",
        "SELECT status, last_error FROM public.background_jobs WHERE id = :i",
        i=job_id,
    )
    assert row == [("queued", "ValueError:JOB_FAILED")]
    output = stream.getvalue()
    assert "worker.job_retry" in output
    assert MARKER not in output
    assert "victim" not in output


def test_unknown_job_type_goes_dead(db: Db) -> None:
    (job_id,) = _enqueue_many(db, "no_such_handler", 1)
    Worker(db.factory("app_worker"), {}).run_once()
    assert db.run(
        "app_worker",
        "SELECT status, last_error FROM public.background_jobs WHERE id = :i",
        i=job_id,
    ) == [("dead", "UnknownJobType:UNKNOWN_JOB_TYPE")]


def test_handler_work_rolls_back_when_the_lease_was_lost(db: Db) -> None:
    """At-least-once: a job may run twice; the late finisher's work is rolled back."""
    (job_id,) = _enqueue_many(db, "slow", 1)
    db.run("app_migrator", "CREATE TABLE public.probe_effects (job_id uuid, worker text)")
    db.run("app_migrator", "GRANT INSERT, SELECT ON public.probe_effects TO app_worker")
    started = threading.Event()
    release = threading.Event()

    def slow(ctx: JobContext) -> None:
        ctx.session.execute(
            text("INSERT INTO public.probe_effects VALUES (:j, :w)"),
            {"j": ctx.job.id, "w": ctx.worker_id},
        )
        if ctx.worker_id == "wA":
            started.set()
            release.wait(30)

    a = Worker(db.factory("app_worker"), {"slow": slow}, worker_id="wA")
    t = threading.Thread(target=a.run_once)
    t.start()
    assert started.wait(30)
    db.run(
        "app_migrator",
        "UPDATE public.background_jobs SET locked_until = now() - interval '1 second' "
        "WHERE id = :i",
        i=job_id,
    )
    b = Worker(db.factory("app_worker"), {"slow": slow}, worker_id="wB")
    assert b.run_once() == 1
    release.set()
    t.join(30)
    effects = db.run("app_migrator", "SELECT worker FROM public.probe_effects")
    assert effects == [("wB",)]
    assert db.run(
        "app_worker", "SELECT status, attempts FROM public.background_jobs WHERE id = :i", i=job_id
    ) == [("succeeded", 2)]
    db.run("app_migrator", "DROP TABLE public.probe_effects")


def test_purge_expired_handler_is_registered_and_runs(db: Db) -> None:
    assert "purge_expired" in HANDLERS
    (job_id,) = _enqueue_many(db, "purge_expired", 1)
    db.run(
        "app_migrator",
        "INSERT INTO public.auth_failure_events (id, occurred_at, event, key_hash) VALUES "
        "(gen_random_uuid(), now() - interval '8 days', 'login_failed', sha256('a'))",
    )
    Worker(db.factory("app_worker"), HANDLERS, maintenance_interval=None).run_once()
    assert db.run("app_worker", "SELECT status FROM public.background_jobs") == [("succeeded",)]
    assert db.run("app_worker", "SELECT count(*) FROM public.auth_failure_events") == [(0,)]
    assert job_id


def test_worker_refuses_a_role_other_than_app_worker(db: Db) -> None:
    with pytest.raises(RuntimeError, match="app_worker"):
        Worker(db.factory("app_api"), HANDLERS).check_role()


# --- the process: python -m app.worker ------------------------------------------------------------


def _env(db: Db, role: str = "app_worker") -> dict[str, str]:
    env = dict(os.environ)
    env.update({"APP_ENV": "test", "DATABASE_URL": db.url(role), "LOG_LEVEL": "INFO"})
    return env


def test_once_drains_and_exits_zero(db: Db) -> None:
    _enqueue_many(db, "purge_expired", 3)
    result = subprocess.run(
        [sys.executable, "-m", "app.worker", "--once"],
        cwd=BACKEND_DIR,
        env=_env(db),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
    assert _statuses(db) == Counter({"succeeded": 3})
    assert "worker.drained" in result.stdout
    assert "postgresql" not in result.stdout + result.stderr


def test_once_refuses_without_database_url_or_with_the_wrong_role(db: Db) -> None:
    env = _env(db)
    env.pop("DATABASE_URL")
    no_url = subprocess.run(
        [sys.executable, "-m", "app.worker", "--once"],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert no_url.returncode == 2
    wrong = subprocess.run(
        [sys.executable, "-m", "app.worker", "--once"],
        cwd=BACKEND_DIR,
        env=_env(db, "app_api"),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert wrong.returncode == 2
    assert "worker.wrong_role" in wrong.stdout


def test_sigterm_stops_the_polling_loop_gracefully(db: Db, tmp_path: Path) -> None:
    heartbeat = tmp_path / "heartbeat"
    proc = subprocess.Popen(  # noqa: S603
        [
            sys.executable,
            "-m",
            "app.worker",
            "--poll-interval",
            "0.2",
            "--heartbeat-file",
            str(heartbeat),
        ],
        cwd=BACKEND_DIR,
        env=_env(db),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 30
        while not heartbeat.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        assert heartbeat.exists(), "worker never wrote its heartbeat"
        _enqueue_many(db, "purge_expired", 1)
        deadline = time.monotonic() + 30
        while _statuses(db) != Counter({"succeeded": 1}) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert _statuses(db) == Counter({"succeeded": 1})
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=20)
    finally:
        if proc.poll() is None:  # pragma: no cover - only on failure
            proc.kill()
    assert proc.returncode == 0, out[-2000:] + err[-2000:]
    assert "worker.stopped" in out
