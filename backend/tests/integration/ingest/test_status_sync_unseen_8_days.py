"""FR-DISC-3.2: the ">= 8 days unseen" branch of the status sync (Phase 1 verification).

``status_candidates`` (``app/jobs/upsert.py``) selects jobs missing from >= 2 full passes OR
unseen for >= 8 days. The existing ingest test drives only the missed-passes branch. Here every
job has ``missed_refreshes`` < 2, so only the 8-day rule can select them:

- pass 1 (fake clock T) stores the synthetic fixtures; pass 2 at T + 8 days + 1 hour is a
  COMPLETE empty pass (missed_refreshes becomes 1, below the 2-pass threshold), and the status
  endpoint is called for the unseen jobs; only the explicit ``closed`` one closes, nothing is
  deleted;
- negative control: the same sequence at T + 8 days - 1 hour makes NO status request and closes
  nothing;
- the selector itself on hand-set rows: unseen 8 days + 1 minute is selected, 8 days - 1 minute
  is not (``missed_refreshes`` = 0 for both).

Synthetic fixtures through fixture HTTP only (D-001); no socket is opened.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from app.jobs.upsert import status_candidates
from app.platform.db import transaction

from tests.integration.conftest import Db
from tests.integration.ingest.helpers import (
    START,
    TWO_PAGES,
    FakeClock,
    Scripted,
    enable_jobicy,
    ingestor,
    valid_ids,
)

EMPTY = ("synthetic_page_empty.json",)
STATUS = "synthetic_status_active_closed_unknown.json"


def _missed(db: Db) -> set[int]:
    return {int(r[0]) for r in db.run("postgres", "SELECT missed_refreshes FROM public.jobs")}


def _closed(db: Db) -> set[str]:
    rows = db.run("postgres", "SELECT source_job_id FROM public.jobs WHERE closed_at IS NOT NULL")
    return {str(r[0]) for r in rows}


@pytest.mark.req("FR-DISC-3.2")
def test_fr_disc_3_2__unseen_for_8_days_triggers_the_status_check(db: Db) -> None:
    enable_jobicy(db)
    clock = FakeClock()
    ingestor(db, Scripted(TWO_PAGES), clock).run_due()
    clock.advance(days=8, hours=1)
    http = Scripted((*EMPTY, STATUS))
    (report,) = ingestor(db, http, clock).run_due()
    assert report.outcome == "complete"
    assert _missed(db) == {1}  # below the 2-pass threshold: only the 8-day rule applies
    status_calls = [r for r in http.requests if r.url.path.endswith("/status")]
    assert len(status_calls) == 1
    assert report.closed == 1
    assert _closed(db) == {"110002"}  # explicit closed only; unknown and absent stay open
    total = db.run("postgres", "SELECT count(*) FROM public.jobs")[0][0]
    assert total == len(valid_ids(*TWO_PAGES))  # never deleted


@pytest.mark.req("FR-DISC-3.2")
def test_fr_disc_3_2__unseen_just_under_8_days_is_not_checked(db: Db) -> None:
    enable_jobicy(db)
    clock = FakeClock()
    ingestor(db, Scripted(TWO_PAGES), clock).run_due()
    clock.advance(days=8, hours=-1)
    http = Scripted(EMPTY)  # a status request would be an "unexpected extra request"
    (report,) = ingestor(db, http, clock).run_due()
    assert report.outcome == "complete"
    assert _missed(db) == {1}
    assert not [r for r in http.requests if r.url.path.endswith("/status")]
    assert report.closed == 0
    assert _closed(db) == set()


@pytest.mark.req("FR-DISC-3.2")
def test_fr_disc_3_2__status_candidates_8_day_boundary(db: Db) -> None:
    enable_jobicy(db)
    ingestor(db, Scripted(TWO_PAGES), FakeClock()).run_due()
    now = START + timedelta(days=30)
    db.run("postgres", "UPDATE public.jobs SET missed_refreshes = 0, last_seen_at = :t", t=now)
    db.run(
        "postgres",
        "UPDATE public.jobs SET last_seen_at = :t WHERE source_job_id = '110001'",
        t=now - timedelta(days=8, minutes=1),
    )
    db.run(
        "postgres",
        "UPDATE public.jobs SET last_seen_at = :t WHERE source_job_id = '110003'",
        t=now - timedelta(days=8) + timedelta(minutes=1),
    )
    # A closed job unseen for 8+ days is not re-checked (it is already closed).
    db.run(
        "postgres",
        "UPDATE public.jobs SET last_seen_at = :t, closed_at = :t WHERE source_job_id = '110004'",
        t=now - timedelta(days=9),
    )
    source_id = db.run("postgres", "SELECT id FROM public.sources WHERE key = 'jobicy'")[0][0]
    with transaction(db.factory("app_worker")) as session:
        ids = status_candidates(session, source_id, now=now, limit=100)
    assert ids == ["110001"]
