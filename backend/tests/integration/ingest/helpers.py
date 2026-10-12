"""Ingestion test plumbing: enable the seeded Jobicy row, a fake clock, fixture HTTP.

All HTTP goes through ``httpx.MockTransport`` serving the SYNTHETIC Jobicy fixtures through the
real ``SafeHttpClient`` (live ingestion is not authorized, D-001). No test opens a socket.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import httpx
from app.sources.adapter import HttpGetter
from app.sources.ingest import Ingestor

from tests.integration.conftest import Db
from tests.unit.sources.jobicy.helpers import ScriptedJobicy, items, load

START = datetime(2026, 10, 12, 8, 0, tzinfo=UTC)
TWO_PAGES = ("synthetic_page1_normal.json", "synthetic_page2_continuation.json")


class FakeClock:
    def __init__(self, now: datetime = START) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


def enable_jobicy(db: Db) -> None:
    """The owner CLI path (app_migrator): complete the register entry, then enable."""
    db.run(
        "app_migrator",
        "UPDATE public.sources SET owner_decision = 'approved', terms_reviewed_on = "
        "DATE '2026-10-12', owner_decision_on = DATE '2026-10-12', enabled = true "
        "WHERE key = 'jobicy'",
    )


def disable_jobicy(db: Db) -> None:
    db.run("app_migrator", "UPDATE public.sources SET enabled = false WHERE key = 'jobicy'")


class Scripted:
    """One ScriptedJobicy per pass; the ingestor asks for a fresh client per pass."""

    def __init__(self, *passes: Sequence[str | httpx.Response]) -> None:
        self.passes = [ScriptedJobicy(p) for p in passes]
        self.used: list[ScriptedJobicy] = []

    def __call__(self, adapter_key: str, allowed_hosts: frozenset[str]) -> HttpGetter:
        assert adapter_key == "jobicy"
        assert allowed_hosts == frozenset({"jobicy.com"})
        script = self.passes.pop(0)
        self.used.append(script)
        return script.client()

    @property
    def requests(self) -> list[httpx.Request]:
        return [r for s in self.used for r in s.requests]


def ingestor(db: Db, http: Scripted, clock: FakeClock) -> Ingestor:
    return Ingestor(db.factory("app_worker"), http, clock=clock)


def valid_ids(*fixtures: str) -> set[str]:
    """Ids of the fixture items the adapter accepts (computed, not hard-coded)."""
    from app.sources.adapter import QuarantineError
    from app.sources.jobicy import JobicyAdapter

    adapter = JobicyAdapter()
    out: set[str] = set()
    for name in fixtures:
        for item in items(name):
            try:
                out.add(adapter.normalize(item, fetched_at=START).source_job_id)
            except QuarantineError:
                continue
    return out


__all__ = ["START", "TWO_PAGES", "FakeClock", "Scripted", "load"]
