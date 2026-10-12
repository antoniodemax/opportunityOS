"""Review fixes M2 (SafeText 422, never 500), M3 (per-user limits, daily report cap) and L5
(cursor bound to the caller) through the real app."""

from __future__ import annotations

import pytest
from app.jobs import repo as jobs_repo
from app.platform import userlimits

from tests.integration.identity.conftest import IdentityEnv, headers
from tests.integration.jobs.test_jobs_api import API, _ingest, _job_id, _signed_in

BAD_TEXT = ("a\x00b", "a‮b", "a⁦b", "a\x1bb", "a\x85b")


def test_profile_free_text_rejects_controls_with_422(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, "h1@example.test")
        for bad in BAD_TEXT:
            r = client.post("/api/v1/me/profile/skills", json={"name": bad}, headers=headers(csrf))
            assert r.status_code == 422, (bad, r.text)
            r = client.patch("/api/v1/me/profile", json={"headline": bad}, headers=headers(csrf))
            assert r.status_code == 422, (bad, r.text)
            r = client.patch("/api/v1/me/profile", json={"languages": [bad]}, headers=headers(csrf))
            assert r.status_code == 422, (bad, r.text)
        r = client.post(
            "/api/v1/me/profile/skills", json={"name": "Line\nbreak"}, headers=headers(csrf)
        )
        assert r.status_code == 422  # single-line field
        r = client.post(
            "/api/v1/me/profile/experiences",
            json={
                "title": "Dev",
                "company": "Acme",
                "start_date": "2020-01-01",
                "description": "line one\n\tline two",
            },
            headers=headers(csrf),
        )
        assert r.status_code == 201, r.text  # multi-line description allows \n and \t


def test_jobs_text_inputs_reject_controls_with_422(ienv: IdentityEnv) -> None:
    _ingest(ienv)
    job = _job_id(ienv, "110001")
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, "h2@example.test")
        for bad in BAD_TEXT:
            assert client.get(API, params={"q": bad}).status_code == 422
            assert client.get(API, params={"company": bad}).status_code == 422
            r = client.post(
                f"{API}/{job}/reports", json={"reason": "spam", "note": bad}, headers=headers(csrf)
            )
            assert r.status_code == 422, (bad, r.text)
        ok = client.post(
            f"{API}/{job}/reports",
            json={"reason": "other", "note": "two\nlines"},
            headers=headers(csrf),
        )
        assert ok.status_code == 201, ok.text


def test_write_and_search_limits_answer_429(
    ienv: IdentityEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ingest(ienv)
    job = _job_id(ienv, "110001")
    monkeypatch.setattr(userlimits, "WRITE", userlimits.UserLimit("write", 2, 60))
    monkeypatch.setattr(userlimits, "SEARCH", userlimits.UserLimit("search", 2, 60))
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, "h3@example.test")
        body = {"saved": True, "dismissed": False}
        codes = [
            client.put(f"{API}/{job}/state", json=body, headers=headers(csrf)).status_code
            for _ in range(3)
        ]
        assert codes == [204, 204, 429]
        limited = client.patch("/api/v1/me/profile", json={}, headers=headers(csrf))
        assert limited.status_code == 429  # profile writes share the per-user R-WRITE bucket
        assert int(limited.headers["retry-after"]) >= 1
        search = [client.get(API, params={"q": "engineer"}).status_code for _ in range(3)]
        assert search == [200, 200, 429]
        assert client.get(API, params={"sort": "fit_desc"}).status_code == 429
        assert client.get(API).status_code == 200  # plain browsing is not a search


def test_daily_report_cap(ienv: IdentityEnv, monkeypatch: pytest.MonkeyPatch) -> None:
    _ingest(ienv)
    monkeypatch.setattr(jobs_repo, "REPORTS_PER_DAY", 1)
    first, second = _job_id(ienv, "110001"), _job_id(ienv, "110002")
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, "h4@example.test")
        r = client.post(f"{API}/{first}/reports", json={"reason": "spam"}, headers=headers(csrf))
        assert r.status_code == 201
        r = client.post(f"{API}/{second}/reports", json={"reason": "spam"}, headers=headers(csrf))
        assert r.status_code == 429


def test_cursor_is_bound_to_the_caller(ienv: IdentityEnv) -> None:
    _ingest(ienv)
    with ienv.client() as a:
        _signed_in(ienv, a, "h5@example.test")
        cursor = a.get(API, params={"limit": 2}).json()["next_cursor"]
        assert a.get(API, params={"limit": 2, "cursor": cursor}).status_code == 200
    with ienv.client() as b:
        _signed_in(ienv, b, "h6@example.test")
        assert b.get(API, params={"limit": 2, "cursor": cursor}).status_code == 400
