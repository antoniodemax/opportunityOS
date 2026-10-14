"""RG5 privacy fixes and test gaps.

- ``POST /me/deletion-status`` has a global per-minute ceiling when per-IP limits are off
  (``priv_deletion_status_global``, migration 0009 scope; RG5 L);
- a user's audit chain still verifies after the user is deleted (the events stay, the
  principal mapping goes).
"""

from __future__ import annotations

import secrets
import uuid

import pytest
from app.audit import record, verify_chain
from app.platform import ratelimit
from app.platform.db import transaction

from tests.integration.conftest import Db, add_user
from tests.integration.identity.conftest import IdentityEnv, headers

GLOBAL = "priv_deletion_status_global"


def _buckets(ienv: IdentityEnv, scope: str) -> int:
    rows = ienv.db.run(
        "postgres",
        "SELECT coalesce(sum(count), 0) FROM public.rate_limit_buckets WHERE scope = :s",
        s=scope,
    )
    return int(rows[0][0])


def test_deletion_status_global_ceiling_applies_when_ip_limits_are_off(
    ienv: IdentityEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert GLOBAL in ratelimit.SCOPES
    assert ratelimit.LIMITS[GLOBAL].window_s == 60  # a per-minute cap
    # a small cap with a long window, so the test cannot straddle a window boundary
    monkeypatch.setitem(ratelimit.LIMITS, GLOBAL, ratelimit.Limit(GLOBAL, 2, 3600))
    with ienv.client() as anon:
        malformed = [
            anon.post(
                "/api/v1/me/deletion-status", json={"token": "short"}, headers=headers()
            ).status_code
            for _ in range(3)
        ]
        assert malformed == [404, 404, 404]  # refused before any database work, uncounted
        assert _buckets(ienv, GLOBAL) == 0
        codes = [
            anon.post(
                "/api/v1/me/deletion-status", json={"token": "A" * 43}, headers=headers()
            ).status_code
            for _ in range(3)
        ]
        assert codes == [404, 404, 429]
        r = anon.post("/api/v1/me/deletion-status", json={"token": "A" * 43}, headers=headers())
        assert r.status_code == 429
        assert int(r.headers["retry-after"]) >= 1
    assert _buckets(ienv, "priv_deletion_status_ip") == 0
    assert _buckets(ienv, GLOBAL) == 4


def test_deletion_status_with_a_trusted_ip_counts_per_ip_not_global(
    ienv: IdentityEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RG5 L3: with a verified ``X-Edge-Auth`` the per-IP scope applies and the global ceiling
    is not touched."""
    from app.main import create_app
    from fastapi.testclient import TestClient

    from tests.conftest import strong_secret

    edge = strong_secret()
    monkeypatch.setenv("TRUSTED_PROXY_SECRET", edge)
    app = create_app()
    trusted = {**headers(), "x-edge-auth": edge, "x-forwarded-for": "198.51.100.7"}
    try:
        with TestClient(app, base_url="https://testserver") as client:
            codes = [
                client.post(
                    "/api/v1/me/deletion-status", json={"token": "A" * 43}, headers=trusted
                ).status_code
                for _ in range(3)
            ]
    finally:
        app.state.db_engine.dispose()
    assert codes == [404, 404, 404]
    assert _buckets(ienv, "priv_deletion_status_ip") == 3
    assert _buckets(ienv, GLOBAL) == 0


def test_rate_limit_hit_accepts_the_new_scope_and_the_check_allows_it(db: Db) -> None:
    rows = db.run(
        "app_api",
        "SELECT public.rate_limit_hit(:s, :k, pg_catalog.to_timestamp(pg_catalog.floor("
        "EXTRACT(EPOCH FROM pg_catalog.clock_timestamp()) / 60) * 60), interval '60 seconds')",
        s=GLOBAL,
        k=secrets.token_bytes(32),
    )
    assert rows == [(1,)]


def test_user_chain_verifies_after_the_user_is_deleted(db: Db) -> None:
    uid, principal = add_user(db, verified=True, status="deletion_requested")
    factory = db.factory("app_api")
    for i in range(3):
        with transaction(factory, user_id=uid) as session:
            record(session, "profile.updated", subject_type="profile", details={"count": i})
    rid = uuid.uuid4()
    db.run(
        "app_migrator",
        "INSERT INTO public.deletion_requests (id, user_audit_principal, requested_at, status, "
        "status_token_hash) VALUES (:i, :p, now() - interval '2 hours', 'queued', :h)",
        i=rid,
        p=principal,
        h=secrets.token_bytes(32),
    )
    assert db.run("app_worker", "SELECT outcome FROM public.delete_user(:r)", r=rid) == [
        ("completed",)
    ]
    assert db.run(
        "postgres", "SELECT count(*) FROM public.audit_principals WHERE user_id = :u", u=uid
    ) == [(0,)]
    for role in ("app_api", "app_worker"):
        with db.conn(role) as conn:
            user_chain = verify_chain(conn, f"u:{principal}")
            assert user_chain.ok, user_chain
            assert user_chain.checked == 3
            system_chain = verify_chain(conn, "system")
            assert system_chain.ok, system_chain
            assert system_chain.checked == 1
