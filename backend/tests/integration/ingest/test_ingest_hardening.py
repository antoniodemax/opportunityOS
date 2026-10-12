"""Review fixes H1, L1, L2, M4 on the ingestion pipeline (fixture HTTP, no socket)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import pytest
from app.sources import ingest
from app.sources.adapter import HttpGetter, NormalizedJob
from app.sources.ingest import KILLED, Ingestor
from app.sources.jobicy import JobicyAdapter
from sqlalchemy import text

from tests.integration.conftest import Db
from tests.integration.ingest.helpers import (
    TWO_PAGES,
    FakeClock,
    Scripted,
    disable_jobicy,
    enable_jobicy,
    ingestor,
    valid_ids,
)

NUL_PAGE = ("synthetic_item_nul_fields.json",)


def _ids(db: Db) -> set[str]:
    return {r[0] for r in db.run("postgres", "SELECT source_job_id FROM public.jobs")}


def _last_run(db: Db) -> tuple[Any, ...]:
    return db.run(
        "postgres",
        "SELECT status, error_summary, failures FROM public.source_runs "
        "ORDER BY started_at DESC LIMIT 1",
    )[0]


def test_nul_bytes_never_stop_the_page_and_never_reach_the_database(db: Db) -> None:
    enable_jobicy(db)
    (report,) = ingestor(db, Scripted(NUL_PAGE), FakeClock()).run_due()
    assert report.status == "success"
    assert {"140001", "140004"} <= _ids(db)  # valid neighbours stored
    assert _ids(db) | {r["item"] for r in _last_run(db)[2]} == {
        "140001",
        "140002",
        "140003",
        "140004",
    }  # every item is either stored or quarantined with a reason
    # text and jsonb cannot hold U+0000 at all (it raises), so a stored row proves it was
    # stripped; the NUL items are stored with the NUL removed, not lost.
    titles = dict(db.run("postgres", "SELECT source_job_id, title FROM public.jobs"))
    assert titles.get("140003") in (None, "Site Reliability Engineer")


def test_db_rejection_quarantines_one_item_and_keeps_the_rest(
    db: Db, monkeypatch: pytest.MonkeyPatch
) -> None:
    enable_jobicy(db)
    real = ingest.upsert_normalized

    def flaky(session: Any, rules: Any, job: NormalizedJob, *, now: datetime) -> Any:
        if job.source_job_id == "110003":
            session.execute(text("SELECT 1 / 0"))  # a database error inside the savepoint
        return real(session, rules, job, now=now)

    monkeypatch.setattr(ingest, "upsert_normalized", flaky)
    (report,) = ingestor(db, Scripted(TWO_PAGES), FakeClock()).run_due()
    assert report.status == "success"
    assert _ids(db) == valid_ids(*TWO_PAGES) - {"110003"}
    assert {"item": "110003", "reason": "db_rejected"} in _last_run(db)[2]


def test_normalize_crash_quarantines_one_item(db: Db) -> None:
    enable_jobicy(db)

    class Buggy(JobicyAdapter):
        def normalize(self, item: Mapping[str, Any], *, fetched_at: datetime) -> NormalizedJob:
            if isinstance(item, Mapping) and item.get("id") == 110001:
                raise RuntimeError("adapter bug")
            return super().normalize(item, fetched_at=fetched_at)

    ing = Ingestor(
        db.factory("app_worker"), Scripted(TWO_PAGES), clock=FakeClock(), adapters={"jobicy": Buggy}
    )
    (report,) = ing.run_due()
    assert report.status == "success"
    assert "110001" not in _ids(db)
    assert {"item": "110001", "reason": "normalize_error"} in _last_run(db)[2]


def test_store_crash_marks_run_failed_and_counts_a_failure(
    db: Db, monkeypatch: pytest.MonkeyPatch
) -> None:
    enable_jobicy(db)

    def boom(*args: Any, **kwargs: Any) -> int:
        raise RuntimeError("unexpected")

    monkeypatch.setattr(ingest, "mark_missed", boom)
    (report,) = ingestor(db, Scripted(TWO_PAGES), FakeClock()).run_due()
    assert report.status == "failed"
    status, error, _ = _last_run(db)
    assert (status, error) == ("failed", "RuntimeError:STORE_FAILED")
    assert db.run(
        "postgres", "SELECT consecutive_failures FROM public.sources WHERE key = 'jobicy'"
    ) == [(1,)]
    assert _ids(db) == set()  # the store transaction rolled back as a whole


def test_run_due_survives_a_crashing_source(db: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    enable_jobicy(db)

    def crash(self: Ingestor, key: str) -> Any:
        raise RuntimeError("claim exploded")

    monkeypatch.setattr(Ingestor, "_claim", crash)
    assert ingestor(db, Scripted(TWO_PAGES), FakeClock()).run_due() == []


def test_kill_switch_flipped_mid_pass_stores_nothing(db: Db) -> None:
    enable_jobicy(db)
    scripted = Scripted(TWO_PAGES)

    def factory(adapter_key: str, allowed: frozenset[str]) -> HttpGetter:
        client = scripted(adapter_key, allowed)
        disable_jobicy(db)  # the owner hits the kill switch while the pass is fetching
        return client

    (report,) = Ingestor(db.factory("app_worker"), factory, clock=FakeClock()).run_due()
    assert report.status == "failed"
    assert _ids(db) == set()
    assert _last_run(db)[1] == KILLED


def test_heartbeat_is_beaten_during_the_pass(db: Db) -> None:
    enable_jobicy(db)
    beats: list[int] = []
    ing = Ingestor(
        db.factory("app_worker"),
        Scripted(TWO_PAGES),
        clock=FakeClock(),
        heartbeat=lambda: beats.append(1),
    )
    ing.run_due()
    assert len(beats) >= 2  # one per page at least


def test_a_fresh_running_run_of_another_worker_is_not_abandoned(db: Db) -> None:
    enable_jobicy(db)
    clock = FakeClock(datetime.now(UTC))
    db.run(
        "postgres",
        "INSERT INTO public.source_runs (id, source_id, started_at, status) SELECT "
        "gen_random_uuid(), id, now() - interval '1 minute', 'running' FROM public.sources",
    )
    ingestor(db, Scripted(TWO_PAGES), clock).run_due()
    statuses = sorted(r[0] for r in db.run("postgres", "SELECT status FROM public.source_runs"))
    assert statuses == ["running", "success"]


def test_host_trigger_fires_only_for_url_columns_and_evidence_url_is_safe(db: Db) -> None:
    """Review L4 (UPDATE OF canonical_url, apply_url, source_id) and L8 (domain)."""
    from sqlalchemy.exc import DBAPIError

    enable_jobicy(db)
    ingestor(db, Scripted(TWO_PAGES), FakeClock()).run_due()
    db.run(
        "app_migrator",
        "UPDATE public.sources SET listing_hosts = ARRAY['other.example'] WHERE key = 'jobicy'",
    )
    # lifecycle update: no URL column touched, so a narrowed allowlist does not block it
    db.run("app_worker", "UPDATE public.jobs SET missed_refreshes = 1")
    with pytest.raises(DBAPIError, match="jobs_url_host_check"):
        db.run("app_worker", "UPDATE public.jobs SET canonical_url = canonical_url")
    with pytest.raises(DBAPIError, match="safe_https_url"):
        db.run(
            "app_worker",
            "UPDATE public.jobs SET sponsorship_status = 'available', "
            "sponsorship_evidence_quote = 'q', sponsorship_evidence_url = 'https://x.example/<a>'",
        )


def test_mass_quarantine_is_partial_degraded_and_never_marks_jobs_missed(db: Db) -> None:
    """Re-review: a pass whose items are (mostly) all quarantined must not count as complete,
    must not age any job toward "may be closed", and must show degraded health."""
    enable_jobicy(db)
    clock = FakeClock()
    ingestor(db, Scripted(TWO_PAGES), clock).run_due()
    stored = _ids(db)

    class AllThrow(JobicyAdapter):
        def normalize(self, item: Mapping[str, Any], *, fetched_at: datetime) -> NormalizedJob:
            raise RuntimeError("adapter bug")

    seen_before = dict(db.run("postgres", "SELECT source_job_id, last_seen_at FROM public.jobs"))
    for _ in range(2):
        clock.advance(hours=7)
        ing = Ingestor(
            db.factory("app_worker"), Scripted(TWO_PAGES), clock=clock,
            adapters={"jobicy": AllThrow},
        )  # fmt: skip
        (report,) = ing.run_due()
        assert report.status == "partial"
        assert _last_run(db)[:2] == ("partial", "QUARANTINE_THRESHOLD")
    assert db.run("postgres", "SELECT DISTINCT missed_refreshes FROM public.jobs") == [(0,)]
    seen_after = dict(db.run("postgres", "SELECT source_job_id, last_seen_at FROM public.jobs"))
    assert all(seen_after[k] > seen_before[k] for k in stored)  # quarantined ids still seen
    failures, last_success = db.run(
        "postgres",
        "SELECT consecutive_failures, last_success_at FROM public.sources WHERE key = 'jobicy'",
    )[0]
    assert failures == 2
    assert last_success == FakeClock().now  # unchanged since the first, healthy pass


def test_one_bad_item_out_of_eight_still_counts_as_complete(db: Db) -> None:
    enable_jobicy(db)

    class OneBad(JobicyAdapter):
        def normalize(self, item: Mapping[str, Any], *, fetched_at: datetime) -> NormalizedJob:
            if isinstance(item, Mapping) and item.get("id") == 110001:
                raise RuntimeError("adapter bug")
            return super().normalize(item, fetched_at=fetched_at)

    # page 1 holds 8 items (page 2 two more); one of them throws
    ing = Ingestor(
        db.factory("app_worker"),
        Scripted(TWO_PAGES),
        clock=FakeClock(),
        adapters={"jobicy": OneBad},
    )
    (report,) = ing.run_due()
    assert report.status == "success"
    assert report.outcome == "complete"
    assert report.quarantined == report.fetched - len(valid_ids(*TWO_PAGES)) + 1
    assert db.run(
        "postgres", "SELECT consecutive_failures FROM public.sources WHERE key = 'jobicy'"
    ) == [(0,)]
