"""RG5 test gap: a source outage surfaces as the API's ``stale`` freshness indicator.

FR-SRC-4.3 / FR-DISC-3: after the last successful pass is more than 24 hours old and the
passes since then failed, every job of the source is reported ``stale`` with
``source.stale = true`` (never silently ``fresh``); a recovered pass clears it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tests.integration.identity.conftest import IdentityEnv, login, register_and_verify
from tests.integration.ingest.helpers import TWO_PAGES, FakeClock, Scripted, enable_jobicy, ingestor


def _due(ienv: IdentityEnv) -> None:
    """Make the next pass due on the fake clock (the owner CLI role may reset the schedule)."""
    ienv.db.run("app_migrator", "UPDATE public.sources SET next_run_at = NULL WHERE key = 'jobicy'")


def test_source_outage_marks_jobs_stale_and_recovery_clears_it(ienv: IdentityEnv) -> None:
    enable_jobicy(ienv.db)
    now = datetime.now(UTC)
    clock = FakeClock(now - timedelta(hours=30))
    ingestor(ienv.db, Scripted(TWO_PAGES), clock).run_due()  # last success 30 h ago
    clock.now = now - timedelta(hours=1)
    _due(ienv)
    (failed,) = ingestor(
        ienv.db, Scripted(("synthetic_500_server_error.json",)), clock
    ).run_due()  # the outage
    assert failed.status == "failed"
    health = ienv.db.run(
        "postgres", "SELECT consecutive_failures FROM public.sources WHERE key = 'jobicy'"
    )
    assert health == [(1,)]

    with ienv.client() as client:
        register_and_verify(ienv, client, "fresh@example.test")
        login(client, "fresh@example.test")
        r = client.get("/api/v1/jobs?limit=50")
        assert r.status_code == 200, r.text
        items = r.json()["items"]
        assert items
        assert {i["freshness"] for i in items} == {"stale"}
        assert {i["source"]["stale"] for i in items} == {True}
        last_success = {i["source"]["last_success_at"] for i in items}
        assert len(last_success) == 1
        assert datetime.fromisoformat(last_success.pop()) <= now - timedelta(hours=29)

        clock.now = datetime.now(UTC)  # the source recovers
        _due(ienv)
        (recovered,) = ingestor(ienv.db, Scripted(TWO_PAGES), clock).run_due()
        assert recovered.status == "success"
        items = client.get("/api/v1/jobs?limit=50").json()["items"]
        assert {i["freshness"] for i in items} == {"fresh"}
        assert {i["source"]["stale"] for i in items} == {False}
