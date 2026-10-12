"""Subprocess entry point for the kill/restart test (P1-T17 acceptance 6, NFR-REL-3.1).

``python -m tests.integration.ingest.kill_worker <worker_db_url> <marker_file> <fetch|store>``
runs the REAL worker loop (``Worker.run_once``) with ingestion as its inline scheduled task,
against fixture HTTP. A hook writes the marker file and then blocks, so the parent can SIGKILL
the process mid-pass: ``fetch`` blocks while serving page 2 (claim committed, nothing stored);
``store`` blocks inside the store transaction after a few upserts (uncommitted rows).
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

import httpx
from app.platform.db import create_db_engine, session_factory
from app.sources import ingest
from app.sources.ingest import Ingestor
from app.worker.loop import ScheduledTask, Worker

from tests.integration.ingest.helpers import TWO_PAGES
from tests.unit.sources.jobicy.helpers import ScriptedJobicy, as_response, load


def _block(marker: Path) -> None:
    marker.write_text("ready", encoding="ascii")
    time.sleep(300)


def main(url: str, marker_path: str, mode: str) -> int:
    marker = Path(marker_path)
    calls = {"n": 0}

    def http_factory(adapter_key: str, allowed: frozenset[str]) -> Any:
        script = ScriptedJobicy(list(TWO_PAGES))
        if mode == "fetch":
            original = script.handler

            def handler(request: httpx.Request) -> httpx.Response:
                if len(script.requests) == 1:  # page 2 requested
                    _block(marker)
                return original(request)

            script.handler = handler  # type: ignore[method-assign]
        return script.client()

    if mode == "store":
        real = ingest.upsert_normalized

        def slow_upsert(*args: Any, **kwargs: Any) -> Any:
            calls["n"] += 1
            result = real(*args, **kwargs)
            if calls["n"] == 3:
                _block(marker)
            return result

        ingest.upsert_normalized = slow_upsert  # type: ignore[assignment]

    engine = create_db_engine(url, pool_size=2, max_overflow=0)
    ingestor = Ingestor(session_factory(engine), http_factory)
    worker = Worker(
        session_factory(engine),
        {},
        maintenance_interval=None,
        scheduled=[ScheduledTask("ingest_sources", 60.0, ingestor.run_due)],
    )
    worker.run_once()
    return 0


if __name__ == "__main__":
    _ = (as_response, load)
    sys.exit(main(*sys.argv[1:4]))
