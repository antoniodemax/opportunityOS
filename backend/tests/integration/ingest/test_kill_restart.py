"""Kill/restart mid-pass (P1-T17 acceptance 6, NFR-REL-3.1): a subprocess worker is SIGKILLed
during a pass (hook in the fixture transport, or inside the store transaction), a new worker
runs the next pass, and the end state has no duplicates and no lost or half-written state."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from app.platform.db import create_db_engine, session_factory
from app.sources.ingest import ABANDONED, Ingestor
from app.worker.loop import ScheduledTask, Worker

from tests.integration.conftest import Db
from tests.integration.ingest.helpers import (
    TWO_PAGES,
    FakeClock,
    Scripted,
    enable_jobicy,
    valid_ids,
)

BACKEND = Path(__file__).resolve().parents[3]


def _kill_mid_pass(db: Db, tmp_path: Path, mode: str) -> None:
    marker = tmp_path / f"marker-{mode}"
    env = {**os.environ, "PYTHONPATH": str(BACKEND)}
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, test-controlled
        [
            sys.executable,
            "-m",
            "tests.integration.ingest.kill_worker",
            db.url("app_worker"),
            str(marker),
            mode,
        ],
        cwd=BACKEND,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 60
        while not marker.exists():
            if proc.poll() is not None:
                err = proc.stderr.read().decode() if proc.stderr else ""
                pytest.fail(f"worker exited early ({proc.returncode}): {err[-2000:]}")
            if time.monotonic() > deadline:
                pytest.fail("worker never reached the kill point")
            time.sleep(0.05)
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert proc.returncode == -signal.SIGKILL


@pytest.mark.parametrize("mode", ["fetch", "store"])
def test_sigkill_mid_pass_then_restart_leaves_no_duplicates_and_no_lost_state(
    db: Db, tmp_path: Path, mode: str
) -> None:
    enable_jobicy(db)
    _kill_mid_pass(db, tmp_path, mode)

    # The killed pass committed its claim (running run, lease, last_pass_at) and nothing else.
    runs = db.run("postgres", "SELECT status FROM public.source_runs")
    assert runs == [("running",)]
    assert db.run("postgres", "SELECT count(*) FROM public.jobs")[0][0] == 0  # rolled back

    # Restart: a new worker after the lease and the hourly minimum interval.
    clock = FakeClock(datetime.now(UTC) + timedelta(hours=2))
    engine = create_db_engine(db.url("app_worker"), pool_size=2, max_overflow=0)
    try:
        factory = session_factory(engine)
        ingestor = Ingestor(factory, Scripted(TWO_PAGES), clock=clock)
        worker = Worker(
            factory,
            {},
            maintenance_interval=None,
            scheduled=[ScheduledTask("ingest_sources", 60.0, ingestor.run_due)],
        )
        worker.run_once()
    finally:
        engine.dispose()

    expected = valid_ids(*TWO_PAGES)
    ids = [r[0] for r in db.run("postgres", "SELECT source_job_id FROM public.jobs")]
    assert sorted(ids) == sorted(expected)  # every job once: no duplicate, none lost
    runs = db.run(
        "postgres", "SELECT status, error_summary FROM public.source_runs ORDER BY started_at"
    )
    assert runs == [("failed", ABANDONED), ("success", None)]
    assert db.run("postgres", "SELECT count(*) FROM public.source_runs WHERE status='running'") == [
        (0,)
    ]
