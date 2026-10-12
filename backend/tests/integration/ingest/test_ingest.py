"""Ingestion pipeline on a real database with fixture HTTP (P1-T17 acceptance 2-5, 3a, 3b).

Synthetic Jobicy fixtures only (D-001: live ingestion not authorized); no socket is opened.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.exc import DBAPIError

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

_CONTENT = (
    "id, source_job_id, title, company, locations, work_arrangement, arrangement_evidence, "
    "country_restrictions, seniority, salary_min, salary_max, salary_currency, salary_period, "
    "description_sanitized, description_text, canonical_url, apply_url, sponsorship_status, "
    "posted_at, fetched_at, raw_hash, dedup_key, updated_at, closed_at"
)


def _jobs(db: Db) -> dict[str, tuple[Any, ...]]:
    rows = db.run("postgres", f"SELECT source_job_id, {_CONTENT} FROM public.jobs")
    return {str(r[0]): r[1:] for r in rows}


def _runs(db: Db) -> list[tuple[Any, ...]]:
    return db.run(
        "postgres",
        "SELECT status, outcome, items_fetched, items_upserted, items_unchanged, "
        "items_quarantined, error_summary, failures FROM public.source_runs ORDER BY started_at",
    )


def _source(db: Db, columns: str) -> tuple[Any, ...]:
    return db.run("postgres", f"SELECT {columns} FROM public.sources WHERE key = 'jobicy'")[0]


def test_jobicy_is_seeded_disabled_and_cannot_be_enabled_incomplete(db: Db) -> None:
    enabled, decision, terms = _source(db, "enabled, owner_decision, terms_reviewed_on")
    assert (enabled, decision, terms) == (False, "pending", None)
    with pytest.raises(DBAPIError, match="ck_sources_enable_complete"):
        db.run("app_migrator", "UPDATE public.sources SET enabled = true WHERE key = 'jobicy'")
    with pytest.raises(DBAPIError, match="permission denied"):
        db.run("app_worker", "UPDATE public.sources SET enabled = true WHERE key = 'jobicy'")


def test_disabled_source_is_never_fetched(db: Db) -> None:
    http = Scripted(TWO_PAGES)
    assert ingestor(db, http, FakeClock()).run_due() == []
    assert http.requests == []
    assert _runs(db) == []


def test_pass_stores_valid_items_with_trusted_input_rules(db: Db) -> None:
    enable_jobicy(db)
    http = Scripted(TWO_PAGES)
    (report,) = ingestor(db, http, FakeClock()).run_due()
    expected = valid_ids(*TWO_PAGES)
    assert report.status == "success"
    assert report.upserted == len(expected)
    assert set(_jobs(db)) == expected
    assert all(r.method == "GET" and r.headers["host"] == "jobicy.com" for r in http.requests)
    for row in db.run(
        "postgres",
        "SELECT apply_url, sponsorship_status, sponsorship_evidence_quote, canonical_url, "
        "description_text FROM public.jobs",
    ):
        assert row[0] is None  # D2
        assert (row[1], row[2]) == ("unstated", None)  # D3
        assert row[3].startswith("https://jobicy.com/")
        assert "<" not in (row[4] or "")  # sanitized text only, never raw HTML
    columns = {
        r[0]
        for r in db.run(
            "postgres",
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'jobs'",
        )
    }
    assert not {c for c in columns if "logo" in c or c in ("raw_description", "raw_html")}
    status, outcome, fetched, upserted, unchanged, quarantined, error, _ = _runs(db)[0]
    assert (status, outcome, fetched, upserted, unchanged) == (
        "success",
        "complete",
        fetched,
        len(expected),
        0,
    )
    assert fetched == upserted + quarantined
    assert error is None
    last_success, last_pass, failures = _source(
        db, "last_success_at, last_pass_at, consecutive_failures"
    )
    assert last_success is not None
    assert last_pass is not None
    assert failures == 0


def test_reingesting_the_same_fixtures_creates_no_duplicates_or_changes(db: Db) -> None:
    enable_jobicy(db)
    clock = FakeClock()
    http = Scripted(TWO_PAGES, TWO_PAGES)
    ingestor(db, http, clock).run_due()
    before = _jobs(db)
    seen_before = dict(db.run("postgres", "SELECT source_job_id, last_seen_at FROM public.jobs"))
    clock.advance(hours=2)
    (report,) = ingestor(db, http, clock).run_due()
    assert report.status == "success"
    assert report.upserted == 0
    assert report.unchanged == len(before)
    assert _jobs(db) == before  # same ids, same content, same updated_at
    seen_after = dict(db.run("postgres", "SELECT source_job_id, last_seen_at FROM public.jobs"))
    assert all(seen_after[k] > seen_before[k] for k in before)
    assert db.run("postgres", "SELECT count(*) FROM public.jobs")[0][0] == len(before)


def test_min_interval_is_honoured_without_any_request(db: Db) -> None:
    enable_jobicy(db)
    clock = FakeClock()
    http = Scripted(TWO_PAGES)
    ingestor(db, http, clock).run_due()
    clock.advance(minutes=30)
    db.run("app_migrator", "UPDATE public.sources SET next_run_at = NULL WHERE key = 'jobicy'")
    reports = ingestor(db, Scripted(), clock).run_due()
    assert [r.status for r in reports] == ["skipped"]
    assert len(_runs(db)) == 1


def test_invalid_items_are_quarantined_with_reason_and_not_retried(db: Db) -> None:
    enable_jobicy(db)
    fixtures = ("synthetic_item_malformed.json",)
    (report,) = ingestor(db, Scripted(fixtures), FakeClock()).run_due()
    assert report.quarantined > 0
    # The malformed fixture is mostly bad items: above the 50% quarantine threshold the pass is
    # recorded `partial` with QUARANTINE_THRESHOLD instead of success (re-review fix).
    assert report.quarantined / report.fetched > 0.5
    assert report.status == "partial"
    assert _runs(db)[0][6] == "QUARANTINE_THRESHOLD"
    failures = _runs(db)[0][7]
    assert len(failures) == report.quarantined
    assert all(set(f) == {"item", "reason"} for f in failures)
    assert set(_jobs(db)) == valid_ids(*fixtures)


def test_injection_item_is_stored_sanitized(db: Db) -> None:
    enable_jobicy(db)
    ingestor(db, Scripted(("synthetic_item_injection.json",)), FakeClock()).run_due()
    for text_, tree in db.run(
        "postgres", "SELECT description_text, description_sanitized::text FROM public.jobs"
    ):
        for needle in ("<script", "javascript:", "onerror"):
            assert needle not in (text_ or "").lower()
            assert needle not in (tree or "").lower()


def test_outage_keeps_existing_jobs_and_records_a_failed_run(db: Db) -> None:
    enable_jobicy(db)
    clock = FakeClock()
    ingestor(db, Scripted(TWO_PAGES), clock).run_due()
    before = _jobs(db)
    last_success = _source(db, "last_success_at")[0]
    clock.advance(hours=2)
    (report,) = ingestor(db, Scripted(("synthetic_500_server_error.json",)), clock).run_due()
    assert report.status == "failed"
    assert _jobs(db) == before
    runs = _runs(db)
    assert runs[-1][0:2] == ("failed", "failed")
    assert runs[-1][6] == "http_500"
    assert _source(db, "last_success_at, consecutive_failures") == (last_success, 1)
    missed = db.run("postgres", "SELECT DISTINCT missed_refreshes FROM public.jobs")
    assert missed == [(0,)]  # a failed pass never counts as a miss (FR-DISC-3)


def test_kill_switch_stops_fetching(db: Db) -> None:
    enable_jobicy(db)
    clock = FakeClock()
    ingestor(db, Scripted(TWO_PAGES), clock).run_due()
    disable_jobicy(db)
    clock.advance(hours=2)
    http = Scripted(TWO_PAGES)
    assert ingestor(db, http, clock).run_due() == []
    assert http.requests == []


def test_tombstoned_posting_is_not_reingested(db: Db) -> None:
    enable_jobicy(db)
    db.run(
        "app_migrator",
        "INSERT INTO public.job_tombstones (id, source_id, source_job_id, reason) "
        "SELECT gen_random_uuid(), id, '110001', 'takedown' FROM public.sources "
        "WHERE key = 'jobicy'",
    )
    (report,) = ingestor(db, Scripted(TWO_PAGES), FakeClock()).run_due()
    assert "110001" not in _jobs(db)
    assert {"item": "110001", "reason": "tombstoned"} in _runs(db)[0][7]
    assert report.quarantined >= 1


def test_missed_full_passes_trigger_status_check_and_only_closed_closes(db: Db) -> None:
    enable_jobicy(db)
    clock = FakeClock()
    ingestor(db, Scripted(TWO_PAGES), clock).run_due()
    empty = ("synthetic_page_empty.json",)
    clock.advance(hours=2)
    ingestor(db, Scripted(empty), clock).run_due()  # miss 1: no status check yet
    clock.advance(hours=2)
    status = "synthetic_status_active_closed_unknown.json"
    http = Scripted((*empty, status))
    (report,) = ingestor(db, http, clock).run_due()  # miss 2 -> status batch
    assert report.closed == 1
    assert any(r.url.path.endswith("/status") for r in http.requests)
    closed = {
        r[0]
        for r in db.run(
            "postgres", "SELECT source_job_id FROM public.jobs WHERE closed_at IS NOT NULL"
        )
    }
    assert closed == {"110002"}  # explicit closed only; unknown/absent stay open
    assert db.run("postgres", "SELECT count(*) FROM public.jobs")[0][0] == len(
        valid_ids(*TWO_PAGES)
    )  # never deleted
    assert _source(db, "last_status_at")[0] is not None


def test_listing_host_trigger_and_url_domain_reject_direct_writes(db: Db) -> None:
    enable_jobicy(db)
    ingestor(db, Scripted(TWO_PAGES), FakeClock()).run_due()
    with pytest.raises(DBAPIError, match="jobs_url_host_check"):
        db.run(
            "app_worker",
            "UPDATE public.jobs SET canonical_url = 'https://evil.example/x' "
            "WHERE source_job_id = '110001'",
        )
    with pytest.raises(DBAPIError, match="jobs_url_host_check"):
        db.run(
            "app_worker",
            "UPDATE public.jobs SET apply_url = 'https://evil.example/apply' "
            "WHERE source_job_id = '110001'",
        )
    for bad in (
        "https://jobicy.com/a<script>",
        'https://jobicy.com/a"b',
        "https://jobicy.com/a'b",
        "http://jobicy.com/x",
        "https://127.0.0.1/x",
        "https://jobicy.com:8443/x",
        "https://user@jobicy.com/x",
    ):
        with pytest.raises(DBAPIError, match="safe_https_url"):
            db.run(
                "app_worker",
                "UPDATE public.jobs SET canonical_url = :u WHERE source_job_id = '110001'",
                u=bad,
            )


def test_retention_purge_deletes_source_runs_older_than_90_days_only(db: Db) -> None:
    enable_jobicy(db)
    ingestor(db, Scripted(TWO_PAGES), FakeClock()).run_due()
    db.run(
        "postgres",
        "INSERT INTO public.source_runs (id, source_id, started_at, status) SELECT "
        "gen_random_uuid(), id, now() - interval '91 days', 'success' FROM public.sources",
    )
    db.run(
        "postgres",
        "INSERT INTO public.source_runs (id, source_id, started_at, status) SELECT "
        "gen_random_uuid(), id, now() - interval '89 days', 'success' FROM public.sources",
    )
    before = db.run("postgres", "SELECT count(*) FROM public.source_runs")[0][0]
    counts = db.run("app_worker", "SELECT * FROM public.retention_purge()")[0]
    assert counts[2] == 1
    assert db.run("postgres", "SELECT count(*) FROM public.source_runs")[0][0] == before - 1
    with pytest.raises(DBAPIError, match="permission denied"):
        db.run("app_worker", "DELETE FROM public.source_runs")
