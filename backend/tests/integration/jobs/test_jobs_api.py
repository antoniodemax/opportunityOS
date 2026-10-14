"""Jobs API and matching wiring end to end (P1-T19, P1-T20 acceptance 4/5/7; API_SPEC 6).

Jobs come from the SYNTHETIC Jobicy fixtures through the real ingestion pipeline (fixture
HTTP, no socket). Response shapes are the ones the SPA decodes (src/api/jobs.ts).
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.integration.identity.conftest import IdentityEnv, headers, login, register_and_verify
from tests.integration.ingest.helpers import (
    TWO_PAGES,
    FakeClock,
    Scripted,
    disable_jobicy,
    enable_jobicy,
    ingestor,
    valid_ids,
)

API = "/api/v1/jobs"


def _ingest(ienv: IdentityEnv) -> None:
    from datetime import UTC, datetime

    enable_jobicy(ienv.db)
    ingestor(ienv.db, Scripted(TWO_PAGES), FakeClock(datetime.now(UTC))).run_due()


def _signed_in(ienv: IdentityEnv, client: TestClient, email: str) -> str:
    register_and_verify(ienv, client, email)
    return login(client, email)


def _all(client: TestClient, query: str = "", limit: int = 3) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(50):
        url = f"{API}?limit={limit}{query}" + (f"&cursor={cursor}" if cursor else "")
        r = client.get(url)
        assert r.status_code == 200, r.text
        body = r.json()
        out.extend(body["items"])
        cursor = body["next_cursor"]
        if cursor is None:
            return out
    raise AssertionError("pagination did not terminate")


def _job_id(ienv: IdentityEnv, source_job_id: str) -> str:
    return str(
        ienv.db.run(
            "postgres", "SELECT id FROM public.jobs WHERE source_job_id = :s", s=source_job_id
        )[0][0]
    )


def test_list_contract_pagination_and_cursor_tampering(ienv: IdentityEnv) -> None:
    _ingest(ienv)
    expected = valid_ids(*TWO_PAGES)
    with ienv.client() as client:
        _signed_in(ienv, client, "j1@example.test")
        r = client.get(f"{API}?limit=3")
        assert r.status_code == 200, r.text
        assert r.headers["cache-control"] == "no-store"
        body = r.json()
        assert body["partial"] is False
        assert body["approx_total"] == len(expected)
        assert len(body["items"]) == 3
        assert body["next_cursor"]
        item = body["items"][0]
        assert item["source"]["attribution_text"] == "Jobs provided by Jobicy"
        assert item["canonical_url"].startswith("https://jobicy.com/")
        assert item["apply_url"] is None
        assert item["sponsorship_status"] == "unstated"
        assert item["state"] == {"saved": False, "dismissed": False}
        assert item["fit"]["algo_version"] == "fit-1"
        assert isinstance(item["fit"]["scored_components"], int)
        assert item["eligibility_summary"] in ("eligible", "ineligible", "unknown")
        assert item["freshness"] in ("fresh", "stale", "may_be_closed")
        assert all(isinstance(loc, str) for loc in item["locations"])
        assert "description_text" not in item
        assert "raw_hash" not in item

        everything = _all(client)
        ids = [i["id"] for i in everything]
        assert len(ids) == len(set(ids)) == len(expected)
        keys = [(i["posted_at"] or i["fetched_at"], i["id"]) for i in everything]
        assert keys == sorted(keys, reverse=True)

        cursor = body["next_cursor"]
        payload, mac = cursor.split(".")
        tampered = payload[:-1] + ("A" if payload[-1] != "A" else "B") + "." + mac
        assert client.get(f"{API}?limit=3&cursor={tampered}").status_code == 400
        assert client.get(f"{API}?limit=3&cursor=garbage").status_code == 400
        other_sort = client.get(f"{API}?limit=3&sort=fit_desc&cursor={cursor}")
        assert other_sort.status_code == 400
        other_filter = client.get(f"{API}?limit=3&has_salary=true&cursor={cursor}")
        assert other_filter.status_code == 400


def test_search_filters_and_injection_strings(ienv: IdentityEnv) -> None:
    _ingest(ienv)
    with ienv.client() as client:
        _signed_in(ienv, client, "j2@example.test")
        hits = _all(client, "&q=Backend")
        assert hits
        assert all("backend" in i["title"].lower() for i in hits)
        for nasty in ("'; drop table jobs;--", "%", "\\", "ünïcødé ✓", '"quoted" OR -x'):
            r = client.get(API, params={"q": nasty})
            assert r.status_code == 200, (nasty, r.text)
        assert client.get(API, params={"q": "x" * 201}).status_code == 422
        assert client.get(API, params={"q": "x" * 10_000}).status_code == 422
        assert client.get(API, params={"sort": "title; drop"}).status_code == 422
        assert client.get(API, params={"country": "kenya"}).status_code == 422
        ww = _all(client, "&work_arrangement=worldwide_remote")
        assert ww
        assert all(i["work_arrangement"] == "worldwide_remote" for i in ww)
        us = _all(client, "&country=US")
        assert us
        assert all(
            "US" in i["country_restrictions"] or i["work_arrangement"] != "country_remote"
            for i in us
        )
        assert _all(client, "&source=nosuchsource") == []
        assert ienv.db.run("postgres", "SELECT count(*) FROM public.jobs")[0][0] > 0


def test_state_save_dismiss_restore_and_errors(ienv: IdentityEnv) -> None:
    _ingest(ienv)
    job = _job_id(ienv, "110001")
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, "j3@example.test")
        url = f"{API}/{job}/state"
        r = client.put(url, json={"saved": True, "dismissed": False}, headers=headers(csrf))
        assert r.status_code == 204, r.text
        assert [i["id"] for i in _all(client, "&state=saved")] == [job]
        r = client.put(url, json={"saved": False, "dismissed": True}, headers=headers(csrf))
        assert r.status_code == 204
        listed = [i["id"] for i in _all(client)]
        assert job not in listed  # hidden by default
        # ...and ONLY that job: every other visible job is still listed (P1-T28 anti-join).
        everything = [i["id"] for i in _all(client, "&state=all")]
        assert sorted(listed) == sorted(i for i in everything if i != job)
        assert len(listed) == len(everything) - 1
        assert [i["id"] for i in _all(client, "&state=dismissed")] == [job]
        assert job in [i["id"] for i in _all(client, "&state=all")]
        r = client.put(url, json={"saved": False, "dismissed": False}, headers=headers(csrf))
        assert r.status_code == 204
        assert job in [i["id"] for i in _all(client)]  # restored
        both = client.put(url, json={"saved": True, "dismissed": True}, headers=headers(csrf))
        assert both.status_code == 422
        extra = {"saved": True, "dismissed": False, "user_id": str(uuid.uuid4())}
        assert client.put(url, json=extra, headers=headers(csrf)).status_code == 422
        missing = f"{API}/{uuid.uuid4()}/state"
        body = {"saved": True, "dismissed": False}
        assert client.put(missing, json=body, headers=headers(csrf)).status_code == 404
        assert client.put(url, json=body, headers=headers()).status_code == 403  # no CSRF


def test_dismissal_is_per_user(ienv: IdentityEnv) -> None:
    """B dismissing X hides X from B only: A still sees X by default and has no dismissals."""
    _ingest(ienv)
    job = _job_id(ienv, "110001")
    with ienv.client() as b:
        csrf_b = _signed_in(ienv, b, "dis-b@example.test")
        body = {"saved": False, "dismissed": True}
        r = b.put(f"{API}/{job}/state", json=body, headers=headers(csrf_b))
        assert r.status_code == 204, r.text
        assert job not in [i["id"] for i in _all(b)]
        assert [i["id"] for i in _all(b, "&state=dismissed")] == [job]
    with ienv.client() as a:
        _signed_in(ienv, a, "dis-a@example.test")
        default = [i["id"] for i in _all(a)]
        assert job in default
        assert len(default) == len(_all(a, "&state=all"))
        assert _all(a, "&state=dismissed") == []
        hit = next(i for i in _all(a) if i["id"] == job)
        assert hit["state"] == {"saved": False, "dismissed": False}


def test_detail_contract_and_disabled_source_is_404(ienv: IdentityEnv) -> None:
    _ingest(ienv)
    job = _job_id(ienv, "110001")
    with ienv.client() as client:
        _signed_in(ienv, client, "j4@example.test")
        r = client.get(f"{API}/{job}")
        assert r.status_code == 200, r.text
        body = r.json()
        assert isinstance(body["description_sanitized"], list)
        assert body["sponsorship"] == {
            "status": "unstated",
            "evidence_quote": None,
            "evidence_url": None,
        }
        assert body["apply_url"] is None
        assert body["arrangement_evidence"]["source"]
        assert body["fit"]["algo_version"] == "fit-1"
        assert {c["name"] for c in body["fit"]["components"]} == {
            "skills",
            "seniority",
            "role",
            "arrangement",
            "salary",
        }
        assert body["eligibility"]["overall"] in ("eligible", "ineligible", "unknown")
        sponsorship = [c for c in body["eligibility"]["constraints"] if c["name"] == "sponsorship"]
        assert all(c["status"] != "eligible" for c in sponsorship)  # unstated never eligible
        assert "description_text" not in body
        assert "raw_hash" not in body
        assert client.get(f"{API}/{uuid.uuid4()}").status_code == 404
        assert client.get(f"{API}/not-a-uuid").status_code == 422
        disable_jobicy(ienv.db)
        assert client.get(f"{API}/{job}").status_code == 404
        assert client.get(f"{API}/{job}/match").status_code == 404
        assert client.get(API).json()["items"] == []


def test_report_once_then_409_and_reason_allowlist(ienv: IdentityEnv) -> None:
    _ingest(ienv)
    job = _job_id(ienv, "110001")
    url = f"{API}/{job}/reports"
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, "j5@example.test")
        r = client.post(url, json={"reason": "spam", "note": " looks fake "}, headers=headers(csrf))
        assert r.status_code == 201, r.text
        assert r.json()["status"] == "open"
        assert r.json()["reason"] == "spam"
        again = client.post(url, json={"reason": "other"}, headers=headers(csrf))
        assert again.status_code == 409
        assert again.json()["error"]["code"] == "CONFLICT"
        for bad in ({"reason": "misleading"}, {"reason": "spam", "note": "x" * 1001}, {}):
            assert client.post(url, json=bad, headers=headers(csrf)).status_code == 422
        missing = f"{API}/{uuid.uuid4()}/reports"
        assert (
            client.post(missing, json={"reason": "spam"}, headers=headers(csrf)).status_code == 404
        )
    with ienv.client() as other:
        csrf_b = _signed_in(ienv, other, "j5b@example.test")
        assert other.post(url, json={"reason": "spam"}, headers=headers(csrf_b)).status_code == 201
    stored = ienv.db.run("postgres", "SELECT note FROM public.job_reports ORDER BY created_at")
    assert stored[0][0] == "looks fake"


def test_match_endpoint_cache_and_profile_revision(ienv: IdentityEnv) -> None:
    _ingest(ienv)
    job = _job_id(ienv, "110001")
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, "j6@example.test")
        first = client.get(f"{API}/{job}/match")
        assert first.status_code == 200, first.text
        m = first.json()
        assert m["algo_version"] == "fit-1"
        assert m["profile_revision"] == 0
        assert set(m) >= {"fit", "eligibility", "high_fit_ineligible"}
        cached = ienv.db.run(
            "postgres", "SELECT profile_revision FROM public.match_results WHERE job_id = :j", j=job
        )
        assert cached == [(0,)]
        again = client.get(f"{API}/{job}/match").json()
        assert again["computed_at"] == m["computed_at"]  # served from the cache

        r = client.post("/api/v1/me/profile/skills", json={"name": "Python"}, headers=headers(csrf))
        assert r.status_code == 201, r.text
        after = client.get(f"{API}/{job}/match").json()
        assert after["profile_revision"] == 1  # the edit bumped the revision: recomputed
        assert after["computed_at"] != m["computed_at"]
        rows = ienv.db.run(
            "postgres",
            "SELECT profile_revision FROM public.match_results WHERE job_id = :j",
            j=job,
        )
        assert rows == [(1,)]  # overwritten, one row per (user, job, algo_version)


def test_only_confirmed_facts_feed_matching(ienv: IdentityEnv) -> None:
    _ingest(ienv)
    job = _job_id(ienv, "110001")  # "Senior Backend Engineer"
    with ienv.client() as client:
        _signed_in(ienv, client, "j7@example.test")
        uid = ienv.db.run(
            "postgres",
            "SELECT id FROM public.users WHERE email_normalized = 'j7@example.test'",
        )[0][0]
        with ienv.db.conn("app_migrator") as conn, conn.begin():
            conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(uid)})
            conn.execute(
                text(
                    "INSERT INTO public.profile_skills (id, user_id, name, source) "
                    "VALUES (gen_random_uuid(), :u, 'Backend', 'resume_extracted')"
                ),
                {"u": uid},
            )
        fit = client.get(f"{API}/{job}/match").json()["fit"]
        skills = next(c for c in fit["components"] if c["name"] == "skills")
        assert skills["scored"] is False
        assert skills["matched"] == []


def test_fit_desc_sort_note_and_order(ienv: IdentityEnv) -> None:
    _ingest(ienv)
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, "j8@example.test")
        client.patch(
            "/api/v1/me/profile",
            json={"work_arrangements": ["worldwide_remote"], "role_preferences": ["Backend"]},
            headers=headers(csrf),
        )
        r = client.get(f"{API}?sort=fit_desc&limit=100")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["sort_note"] == "fit ranking limited to top 500 matches of filters"
        scores = [i["fit"]["score"] for i in body["items"]]
        numeric = [float(s) for s in scores if s is not None]
        assert numeric == sorted(numeric, reverse=True)
        paged = _all(client, "&sort=fit_desc", limit=4)
        assert [i["id"] for i in paged] == [i["id"] for i in body["items"]]


def test_anonymous_and_unverified_are_refused(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        assert client.get(API).status_code == 401
        assert client.get(f"{API}/{uuid.uuid4()}/match").status_code == 401
