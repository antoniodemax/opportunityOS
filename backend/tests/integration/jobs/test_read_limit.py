"""R-READ per-user limit on authenticated GETs (API_SPEC 1.7: 300 per user per minute; scope
``read`` in the fixed DATABASE_SCHEMA 3.5 list): jobs, profile, ``GET /auth/session``
(EP-AUTH-06) and ``GET /me/policy-acceptances`` (EP-PRIV-06).

Scope notes (API_SPEC 1.7): ``GET /me/export`` is governed by R-EXPORT (3 per user per day), not
R-READ. ``GET /jobs`` with ``q`` or ``sort=fit_desc`` counts against BOTH R-READ and R-SEARCH.

Window: the limit is patched small and its window to one day (the longest ``rate_limit_hit``
allows). Buckets are aligned to the epoch (``floor(now / window) * window``), so a day bucket
still resets at 00:00 UTC; a run straddling UTC midnight could see a fresh bucket mid-test. That
residual is accepted (seconds per day); the window cannot be pinned without a DB clock seam.
"""

from __future__ import annotations

import pytest
from app.platform import userlimits

from tests.integration.identity.conftest import IdentityEnv, headers
from tests.integration.jobs.test_jobs_api import API, _ingest, _job_id, _signed_in

pytestmark = pytest.mark.sec("SEC-RL-01")

DAY = 86_400


def test_documented_default_is_300_per_user_per_minute() -> None:
    assert userlimits.UserLimit("read", 300, 60) == userlimits.READ


def test_read_limit_answers_429_with_retry_after_per_user(
    ienv: IdentityEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ingest(ienv)
    job = _job_id(ienv, "110001")
    monkeypatch.setattr(userlimits, "READ", userlimits.UserLimit("read", 4, DAY))
    with ienv.client() as a:
        csrf = _signed_in(ienv, a, "rr1@example.test")
        reads = [
            a.get(API).status_code,
            a.get(f"{API}/{job}").status_code,
            a.get(f"{API}/{job}/match").status_code,
            a.get("/api/v1/me/profile").status_code,
        ]
        assert reads == [200, 200, 200, 200]
        for path in (
            API,
            f"{API}/{job}",
            f"{API}/{job}/match",
            "/api/v1/me/profile",
            "/api/v1/me/profile/skills",
            "/api/v1/auth/session",  # EP-AUTH-06 (review M1)
            "/api/v1/me/policy-acceptances",  # EP-PRIV-06 (review M2)
        ):
            r = a.get(path)
            assert r.status_code == 429, (path, r.text)
            assert r.json()["error"]["code"] == "RATE_LIMITED"
            assert 1 <= int(r.headers["retry-after"]) <= DAY
            assert r.headers["cache-control"] == "no-store"
        # Writes use their own R-WRITE bucket: an exhausted read bucket does not block them.
        put = a.put(
            f"{API}/{job}/state", json={"saved": True, "dismissed": False}, headers=headers(csrf)
        )
        assert put.status_code == 204, put.text
    with ienv.client() as b:  # per user: another account is unaffected
        _signed_in(ienv, b, "rr2@example.test")
        assert b.get(API).status_code == 200
        assert b.get("/api/v1/me/profile/skills").status_code == 200
    rows = ienv.db.run(
        "postgres",
        "SELECT count(*), max(count) FROM public.rate_limit_buckets WHERE scope = 'read'",
    )
    assert rows == [(2, 11)]  # one HMAC-keyed bucket per user; user A counted 11 reads


def test_session_and_policy_acceptances_count_as_reads(
    ienv: IdentityEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(userlimits, "READ", userlimits.UserLimit("read", 2, DAY))
    with ienv.client() as c:
        _signed_in(ienv, c, "rr3@example.test")
        assert c.get("/api/v1/auth/session").status_code == 200
        assert c.get("/api/v1/me/policy-acceptances").status_code == 200
        for path in ("/api/v1/auth/session", "/api/v1/me/policy-acceptances"):
            r = c.get(path)
            assert r.status_code == 429, (path, r.text)
            assert int(r.headers["retry-after"]) >= 1


def test_unauthenticated_get_is_401_not_counted(ienv: IdentityEnv) -> None:
    with ienv.client() as anon:
        assert anon.get(API).status_code == 401
        assert anon.get("/api/v1/me/profile").status_code == 401
        assert anon.get("/api/v1/auth/session").status_code == 401
        assert anon.get("/api/v1/me/policy-acceptances").status_code == 401
    rows = ienv.db.run(
        "postgres", "SELECT count(*) FROM public.rate_limit_buckets WHERE scope = 'read'"
    )
    assert rows == [(0,)]
