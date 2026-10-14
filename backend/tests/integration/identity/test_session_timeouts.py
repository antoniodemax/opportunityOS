"""FR-AUTH-3.3: session idle (30 min) and absolute (8 h) timeouts (Phase 1 verification).

The database clock is not fakeable (TEST_STRATEGY 4.1): ``session_lookup`` compares against
``clock_timestamp()``. So, as the superuser in the scratch database (an impossible-by-API state,
labelled), the test moves a live session's timestamps into the past and drives a real request
through the cookie. Margins are minutes, never milliseconds.

- configured: ``session_create`` sets idle = created + 30 min and absolute = created + 8 h; a
  request after > 1 min of inactivity slides idle to last_seen + 30 min and never moves absolute;
- idle: last seen 29 min ago -> 200 (just under); 31 min ago -> 401 SESSION_EXPIRED, and it
  stays expired (a refused lookup does not touch the row);
- absolute: created 7 h 59 min ago (active a moment ago) -> 200; created 8 h 1 min ago and
  active a moment ago (idle still valid) -> 401 SESSION_EXPIRED: activity cannot extend a
  session past its absolute limit.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from tests.integration.identity.conftest import IdentityEnv, login, register_and_verify

SESSION = "/api/v1/auth/session"


def _only_session(ienv: IdentityEnv) -> tuple[object, ...]:
    rows = ienv.db.run(
        "postgres",
        "SELECT id, created_at, last_seen_at, idle_expires_at, absolute_expires_at "
        "FROM public.sessions WHERE revoked_at IS NULL",
    )
    assert len(rows) == 1, rows
    return rows[0]


def _set_age(ienv: IdentityEnv, *, created_ago: str, last_seen_ago: str) -> None:
    """Superuser rewrite of the live session as if created/last seen that long ago, with the
    expiry columns derived exactly as ``session_create``/``session_touch`` derive them."""
    ienv.db.run(
        "postgres",
        "UPDATE public.sessions SET "
        "  created_at = now() - CAST(:c AS interval), "
        "  last_seen_at = now() - CAST(:l AS interval), "
        "  idle_expires_at = now() - CAST(:l AS interval) + interval '30 minutes', "
        "  absolute_expires_at = now() - CAST(:c AS interval) + interval '8 hours' "
        "WHERE revoked_at IS NULL",
        c=created_ago,
        l=last_seen_ago,
    )


def _expired(client: TestClient) -> None:
    r = client.get(SESSION)
    assert r.status_code == 401, r.text
    assert r.json()["error"]["code"] == "SESSION_EXPIRED"


@pytest.mark.req("FR-AUTH-3.3")
def test_fr_auth_3_3__configured_lifetimes_and_sliding_idle_window(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        register_and_verify(ienv, client, "life@example.test")
        login(client, "life@example.test")
        _sid, created, last_seen, idle, absolute = _only_session(ienv)
        assert idle - created == timedelta(minutes=30)  # type: ignore[operator]
        assert absolute - created == timedelta(hours=8)  # type: ignore[operator]
        assert last_seen == created

        _set_age(ienv, created_ago="10 minutes", last_seen_ago="5 minutes")
        before = _only_session(ienv)
        assert client.get(SESSION).status_code == 200
        _sid, _created, last_seen, idle, absolute = _only_session(ienv)
        assert last_seen > before[2]  # type: ignore[operator]
        assert idle - last_seen == timedelta(minutes=30)  # type: ignore[operator]
        assert absolute == before[4]  # activity never extends the absolute limit


@pytest.mark.req("FR-AUTH-3.3")
def test_fr_auth_3_3__idle_timeout_30_minutes(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        register_and_verify(ienv, client, "idle@example.test")
        login(client, "idle@example.test")

        _set_age(ienv, created_ago="40 minutes", last_seen_ago="29 minutes")  # just under
        assert client.get(SESSION).status_code == 200

        _set_age(ienv, created_ago="40 minutes", last_seen_ago="31 minutes")  # just over
        _expired(client)
        _expired(client)  # the refused request did not slide the window
        untouched = ienv.db.run(
            "postgres",
            "SELECT last_seen_at < now() - interval '30 minutes', idle_expires_at < now() "
            "FROM public.sessions WHERE revoked_at IS NULL",
        )
        assert untouched == [(True, True)]


@pytest.mark.req("FR-AUTH-3.3")
def test_fr_auth_3_3__absolute_timeout_8_hours(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        register_and_verify(ienv, client, "abs@example.test")
        login(client, "abs@example.test")

        _set_age(ienv, created_ago="7 hours 59 minutes", last_seen_ago="2 minutes")  # under
        assert client.get(SESSION).status_code == 200

        # Active two minutes ago (idle valid until +28 min), but past 8 h since creation.
        _set_age(ienv, created_ago="8 hours 1 minute", last_seen_ago="2 minutes")
        _expired(client)
        # Protected data routes refuse it too, not just the session probe.
        r = client.get("/api/v1/jobs")
        assert r.status_code == 401, r.text
        assert r.json()["error"]["code"] == "SESSION_EXPIRED"
