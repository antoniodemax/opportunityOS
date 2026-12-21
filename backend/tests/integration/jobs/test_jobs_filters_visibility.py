"""FR-DISC-4.1 filter results and FR-DISC-3.2/3.3 visibility, asserted as exact sets.

Jobs come from the synthetic Jobicy fixtures through the real ingestion pipeline. The filter
columns are then set to known values by the superuser in the scratch database (labelled:
crafted rows, TEST_STRATEGY 4.1), so each filter has a deterministic expected result set,
including boundary and non-matching rows. Everything is read through ``GET /api/v1/jobs`` as a
verified user.

Implemented semantics asserted here (``app/jobs/repo.py``): ``company`` is a case-insensitive
EXACT match (no substring); ``seniority`` is case-insensitive equality; ``has_salary`` means
salary_min or salary_max present; ``posted_within_days`` compares
``coalesce(posted_at, fetched_at)`` with now(); jobs past ``expires_at`` are never listed and
their detail is 404; jobs unseen for >= 8 days are "may be closed": hidden by default, listed
with ``include_closed=true`` and freshness ``may_be_closed``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.integration.identity.conftest import IdentityEnv, headers, login, register_and_verify
from tests.integration.ingest.helpers import TWO_PAGES, FakeClock, Scripted, enable_jobicy, ingestor

API = "/api/v1/jobs"


def _ingest(ienv: IdentityEnv) -> set[str]:
    enable_jobicy(ienv.db)
    ingestor(ienv.db, Scripted(TWO_PAGES), FakeClock(datetime.now(UTC))).run_due()
    return {str(r[0]) for r in ienv.db.run("postgres", "SELECT source_job_id FROM public.jobs")}


def _set(ienv: IdentityEnv, sql: str, ids: tuple[str, ...] | None = None, **params: Any) -> None:
    """Superuser UPDATE of crafted values; ``ids`` limits it to those source job ids."""
    where = "" if ids is None else " WHERE source_job_id = ANY(CAST(:ids AS text[]))"
    extra = {} if ids is None else {"ids": list(ids)}
    ienv.db.run("postgres", f"UPDATE public.jobs SET {sql}{where}", **params, **extra)


def _ids(ienv: IdentityEnv, client: TestClient, query: str = "") -> set[str]:
    """source_job_ids of every listed job (all pages)."""
    found: list[str] = []
    cursor: str | None = None
    for _ in range(20):
        url = f"{API}?limit=100{query}" + (f"&cursor={cursor}" if cursor else "")
        r = client.get(url)
        assert r.status_code == 200, (url, r.text)
        body = r.json()
        found.extend(i["id"] for i in body["items"])
        cursor = body["next_cursor"]
        if cursor is None:
            break
    else:  # pragma: no cover - pagination guard
        raise AssertionError("pagination did not terminate")
    assert len(found) == len(set(found))
    by_id = dict(ienv.db.run("postgres", "SELECT id::text, source_job_id FROM public.jobs"))
    return {str(by_id[i]) for i in found}


def _assert_count_matches_listing(
    ienv: IdentityEnv, client: TestClient, query: str = ""
) -> set[str]:
    response = client.get(f"{API}?limit=1{query}")
    assert response.status_code == 200, response.text
    listed = _ids(ienv, client, query)
    assert response.json()["approx_total"] == len(listed)
    return listed


def _signed_in(ienv: IdentityEnv, client: TestClient, email: str) -> None:
    register_and_verify(ienv, client, email)
    login(client, email)


@pytest.mark.req("FR-DISC-4.1")
def test_fr_disc_4_1__company_seniority_salary_and_posted_within_filters(
    ienv: IdentityEnv,
) -> None:
    every = _ingest(ienv)
    assert {"110001", "110002", "110003", "110004", "110005", "110006", "110007"} <= every
    _set(
        ienv,
        "company = 'Unrelated Co ' || source_job_id, seniority = NULL, salary_min = NULL, "
        "salary_max = NULL, salary_currency = NULL, salary_period = NULL, "
        "posted_at = now() - interval '30 days'",
    )
    _set(ienv, "company = 'Acme Remote Ltd'", ("110001",))
    _set(ienv, "company = 'ACME REMOTE LTD'", ("110002",))
    _set(ienv, "company = 'Acme Remote Ltd. Holdings'", ("110003",))  # superstring: no match
    _set(ienv, "seniority = 'senior'", ("110001", "110004"))
    _set(ienv, "seniority = 'Lead'", ("110003",))
    _set(ienv, "seniority = 'junior'", ("110005",))
    _set(ienv, "salary_min = 90000, salary_currency = 'USD', salary_period = 'year'", ("110001",))
    _set(ienv, "salary_max = 5000, salary_currency = 'EUR', salary_period = 'month'", ("110005",))
    _set(ienv, "posted_at = now() - interval '1 day'", ("110001",))
    _set(ienv, "posted_at = now() - interval '6 days 23 hours'", ("110002",))  # just inside 7
    _set(ienv, "posted_at = now() - interval '7 days 1 hour'", ("110003",))  # just outside 7
    _set(ienv, "posted_at = NULL", ("110006",))  # falls back to fetched_at (just now)

    with ienv.client() as client:
        _signed_in(ienv, client, "filters@example.test")
        assert _ids(ienv, client) == every  # the crafted rows are all visible unfiltered

        assert _ids(ienv, client, "&company=acme%20remote%20ltd") == {"110001", "110002"}
        assert _ids(ienv, client, "&company=ACME%20Remote%20Ltd") == {"110001", "110002"}
        assert _ids(ienv, client, "&company=Acme") == set()  # exact match, not substring
        assert _ids(ienv, client, "&company=Nobody%20Inc") == set()

        assert _ids(ienv, client, "&seniority=senior") == {"110001", "110004"}
        assert _ids(ienv, client, "&seniority=lead") == {"110003"}
        assert _ids(ienv, client, "&seniority=executive") == set()
        assert client.get(f"{API}?seniority=wizard").status_code == 422

        assert _ids(ienv, client, "&has_salary=true") == {"110001", "110005"}
        assert _ids(ienv, client, "&has_salary=false") == every - {"110001", "110005"}

        assert _ids(ienv, client, "&posted_within_days=7") == {"110001", "110002", "110006"}
        assert _ids(ienv, client, "&posted_within_days=2") == {"110001", "110006"}
        assert _ids(ienv, client, "&posted_within_days=31") == every
        for bad in ("0", "366", "-1", "x"):
            assert client.get(f"{API}?posted_within_days={bad}").status_code == 422

        # Filters combine with AND.
        assert _ids(ienv, client, "&company=acme%20remote%20ltd&has_salary=true") == {"110001"}
        assert _ids(ienv, client, "&seniority=senior&posted_within_days=7") == {"110001"}
        assert _ids(ienv, client, "&seniority=junior&has_salary=false") == set()


@pytest.mark.req("FR-DISC-3.3")
def test_fr_disc_3_3__jobs_past_expires_at_are_excluded(ienv: IdentityEnv) -> None:
    every = _ingest(ienv)
    _set(ienv, "expires_at = now() - interval '1 minute'", ("110001",))
    _set(ienv, "expires_at = now() + interval '1 hour'", ("110002",))  # control: not yet
    expired_id = str(
        ienv.db.run("postgres", "SELECT id FROM public.jobs WHERE source_job_id = '110001'")[0][0]
    )
    live_id = str(
        ienv.db.run("postgres", "SELECT id FROM public.jobs WHERE source_job_id = '110002'")[0][0]
    )
    with ienv.client() as client:
        _signed_in(ienv, client, "expiry@example.test")
        assert _ids(ienv, client) == every - {"110001"}
        assert _ids(ienv, client, "&include_closed=true") == every - {"110001"}
        assert _ids(ienv, client, "&state=all") == every - {"110001"}
        assert client.get(f"{API}/{expired_id}").status_code == 404
        assert client.get(f"{API}/{live_id}").status_code == 200
    # Excluded, not deleted.
    assert ienv.db.run("postgres", "SELECT count(*) FROM public.jobs")[0][0] == len(every)


@pytest.mark.req("FR-DISC-3.2")
def test_fr_disc_3_2__unseen_for_8_days_is_may_be_closed_not_deleted(ienv: IdentityEnv) -> None:
    every = _ingest(ienv)
    _set(ienv, "last_seen_at = now() - interval '8 days 1 hour'", ("110001",))
    _set(ienv, "last_seen_at = now() - interval '7 days 23 hours'", ("110002",))  # control
    with ienv.client() as client:
        _signed_in(ienv, client, "unseen@example.test")
        assert _ids(ienv, client) == every - {"110001"}
        assert _ids(ienv, client, "&include_closed=true") == every
        r = client.get(f"{API}?limit=100&include_closed=true")
        assert r.status_code == 200
        by_id = dict(ienv.db.run("postgres", "SELECT id::text, source_job_id FROM public.jobs"))
        freshness = {by_id[i["id"]]: i["freshness"] for i in r.json()["items"]}
        assert freshness["110001"] == "may_be_closed"
        assert freshness["110002"] != "may_be_closed"
    assert ienv.db.run("postgres", "SELECT count(*) FROM public.jobs")[0][0] == len(every)


def test_jobs_approx_total_uses_the_same_visibility_and_user_filters(
    ienv: IdentityEnv,
) -> None:
    every = _ingest(ienv)
    assert {"110001", "110002", "110003", "110004", "110005", "110006"} <= every
    _set(ienv, "expires_at = now() - interval '1 minute'", ("110001",))
    _set(ienv, "taken_down_at = now()", ("110002",))
    _set(ienv, "closed_at = now()", ("110004",))
    _set(ienv, "last_seen_at = now() - interval '8 days 1 hour'", ("110005",))
    ienv.db.run(
        "postgres",
        "INSERT INTO public.job_tombstones (id, source_id, source_job_id, reason) "
        "SELECT gen_random_uuid(), source_id, source_job_id, 'owner_request' FROM public.jobs "
        "WHERE source_job_id = '110003'",
    )

    with ienv.client() as client:
        register_and_verify(ienv, client, "count-filters@example.test")
        csrf = login(client, "count-filters@example.test")
        dismissed = str(
            ienv.db.run("postgres", "SELECT id FROM public.jobs WHERE source_job_id = '110006'")[0][
                0
            ]
        )
        response = client.put(
            f"{API}/{dismissed}/state",
            json={"saved": False, "dismissed": True},
            headers=headers(csrf),
        )
        assert response.status_code == 204, response.text

        assert _assert_count_matches_listing(ienv, client) == (
            every - {"110001", "110002", "110003", "110004", "110005", "110006"}
        )
        assert _assert_count_matches_listing(ienv, client, "&state=all") == (
            every - {"110001", "110002", "110003", "110004", "110005"}
        )
        assert _assert_count_matches_listing(ienv, client, "&include_closed=true") == (
            every - {"110001", "110002", "110003", "110006"}
        )
        assert _assert_count_matches_listing(ienv, client, "&state=all&include_closed=true") == (
            every - {"110001", "110002", "110003"}
        )
        assert _assert_count_matches_listing(ienv, client, "&state=dismissed") == {"110006"}

    with ienv.client() as another_client:
        _signed_in(ienv, another_client, "count-other-user@example.test")
        assert _assert_count_matches_listing(ienv, another_client) == (
            every - {"110001", "110002", "110003", "110004", "110005"}
        )

    from tests.integration.ingest.helpers import disable_jobicy

    disable_jobicy(ienv.db)
    with ienv.client() as client:
        _signed_in(ienv, client, "count-disabled-source@example.test")
        assert _assert_count_matches_listing(ienv, client) == set()
