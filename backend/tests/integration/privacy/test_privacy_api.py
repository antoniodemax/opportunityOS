"""Privacy endpoints end to end (P1-T21; API_SPEC EP-PRIV-03/04/05/06).

Export (FR-PRIV-1), deletion request and status (FR-PRIV-2), acceptance history (FR-PRIV-3).
SEC-DB-17 (deletion-request case): the status token is never readable at rest.
SEC-AUTH-12: no route accepts the status token in a path or query string.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from app.email.outbox import OutboxSender
from app.platform.registry import USER_OWNED
from app.worker.handlers import build_handlers
from app.worker.loop import Worker
from fastapi.testclient import TestClient

from tests.integration.identity.conftest import (
    PASSWORD,
    IdentityEnv,
    headers,
    login,
    register_and_verify,
)
from tests.integration.identity.test_identity_flow import _needles, _scan_readable
from tests.integration.ingest.helpers import TWO_PAGES, FakeClock, Scripted, enable_jobicy, ingestor

SAME = {"sec-fetch-site": "same-origin"}


def _signed_in(ienv: IdentityEnv, client: TestClient, email: str) -> str:
    register_and_verify(ienv, client, email)
    return login(client, email)


def _reauth(client: TestClient, csrf: str) -> None:
    r = client.post("/api/v1/auth/reauth", json={"password": PASSWORD}, headers=headers(csrf))
    assert r.status_code == 204, r.text


def _seed_user_data(ienv: IdentityEnv, client: TestClient, csrf: str) -> None:
    from datetime import UTC

    enable_jobicy(ienv.db)
    ingestor(ienv.db, Scripted(TWO_PAGES), FakeClock(datetime.now(UTC))).run_due()
    job = str(ienv.db.run("postgres", "SELECT id FROM public.jobs ORDER BY id LIMIT 1")[0][0])
    r = client.post("/api/v1/me/profile/skills", json={"name": "Python"}, headers=headers(csrf))
    assert r.status_code == 201, r.text
    r = client.patch(
        "/api/v1/me/profile", json={"role_preferences": ["Backend"]}, headers=headers(csrf)
    )
    assert r.status_code == 200, r.text
    r = client.put(
        f"/api/v1/jobs/{job}/state", json={"saved": True, "dismissed": False}, headers=headers(csrf)
    )
    assert r.status_code == 204, r.text
    r = client.post(f"/api/v1/jobs/{job}/reports", json={"reason": "spam"}, headers=headers(csrf))
    assert r.status_code == 201, r.text
    assert client.get("/api/v1/jobs?limit=5").status_code == 200  # writes match cache rows


def _email_hits(ienv: IdentityEnv, email: str) -> list[str]:
    """Every column of every public table, read as the superuser (no grant or RLS hides a row),
    searched for the address case-insensitively."""
    hits: list[str] = []
    columns = ienv.db.run(
        "postgres",
        "SELECT c.relname, a.attname FROM pg_catalog.pg_class c "
        "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
        "JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid "
        "WHERE n.nspname = 'public' AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped",
    )
    for table, column in columns:
        found = ienv.db.run(
            "postgres",
            f'SELECT count(*) FROM public."{table}" '  # catalog identifiers only
            f'WHERE position(:e in lower("{column}"::text)) > 0',
            e=email.lower(),
        )
        if found[0][0]:
            hits.append(f"{table}.{column}")
    return hits


def _keys(value: object) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in _keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in _keys(v)}
    return set()


# --- EP-PRIV-03 export ----------------------------------------------------------------------------


def test_export_requires_reauth_and_same_origin_then_returns_the_users_data(
    ienv: IdentityEnv,
) -> None:
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, "exp@example.test")
        _seed_user_data(ienv, client, csrf)
        r = client.get("/api/v1/me/export", headers=SAME)
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "REAUTH_REQUIRED"
        _reauth(client, csrf)
        for bad in ({}, {"sec-fetch-site": "cross-site"}, {"sec-fetch-site": "same-site"}):
            r = client.get("/api/v1/me/export", headers=bad)
            assert r.status_code == 403, bad
            assert r.json()["error"]["code"] == "CSRF_FAILED"
        r = client.get("/api/v1/me/export", headers=SAME)
        assert r.status_code == 200, r.text
        assert r.headers["content-type"].startswith("application/json")
        assert r.headers["content-disposition"].startswith("attachment;")
        assert r.headers["cache-control"] == "no-store"
        body = json.loads(r.content)
    assert body["account"]["email"] == "exp@example.test"
    assert [s["name"] for s in body["profile"]["skills"]] == ["Python"]
    assert body["profile"]["preferences"]["role_preferences"] == ["Backend"]
    assert [s["saved"] for s in body["job_states"]] == [True]
    assert [r["reason"] for r in body["job_reports"]] == ["spam"]
    assert {a["kind"] for a in body["policy_acceptances"]} == {"terms", "privacy"}
    assert "match_results" not in body
    assert "matches" not in body
    keys = _keys(body)
    assert not {k for k in keys if "hash" in k and k != "content_hash"}
    assert not {k for k in keys if "token" in k or "password" in k}
    audited = ienv.db.run(
        "postgres", "SELECT count(*) FROM public.audit_events WHERE action = 'privacy.export'"
    )
    assert audited == [(1,)]


def test_export_is_rate_limited_per_user_per_day(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, "exp2@example.test")
        _reauth(client, csrf)
        codes = [client.get("/api/v1/me/export", headers=SAME).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


# --- EP-PRIV-04/05 deletion -----------------------------------------------------------------------


def _request_deletion(ienv: IdentityEnv, client: TestClient, csrf: str) -> dict[str, object]:
    _reauth(client, csrf)
    r = client.post("/api/v1/me/deletion", json={"confirm": "DELETE"}, headers=headers(csrf))
    assert r.status_code == 202, r.text
    return dict(r.json())


def test_deletion_request_needs_reauth_and_exact_confirmation(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, "del0@example.test")
        r = client.post("/api/v1/me/deletion", json={"confirm": "DELETE"}, headers=headers(csrf))
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "REAUTH_REQUIRED"
        _reauth(client, csrf)
        for bad in ({}, {"confirm": "delete"}, {"confirm": "DELETE", "extra": 1}):
            r = client.post("/api/v1/me/deletion", json=bad, headers=headers(csrf))
            assert r.status_code == 422, bad
        r = client.post("/api/v1/me/deletion", json={"confirm": "DELETE"}, headers=headers())
        assert r.status_code == 403  # CSRF token required
    assert ienv.db.run("postgres", "SELECT count(*) FROM public.deletion_requests") == [(0,)]


@pytest.mark.sec("SEC-DB-17")
def test_deletion_request_revokes_sessions_enqueues_sealed_mail_and_purge_job(
    ienv: IdentityEnv,
) -> None:
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, "del1@example.test")
        before = datetime.now().astimezone()
        body = _request_deletion(ienv, client, csrf)
        assert body["status"] == "queued"
        expected_by = datetime.fromisoformat(str(body["expected_by"]))
        assert expected_by >= before + timedelta(minutes=60)
        # every session is revoked at once: the cookie no longer works
        assert client.get("/api/v1/auth/session").status_code == 401
    uid = ienv.db.run("postgres", "SELECT id, status FROM public.users")[0]
    assert uid[1] == "deletion_requested"
    assert ienv.db.run(
        "postgres", "SELECT count(*) FROM public.sessions WHERE revoked_at IS NULL"
    ) == [(0,)]
    request_id = str(ienv.db.run("postgres", "SELECT id FROM public.deletion_requests")[0][0])
    jobs = ienv.db.run(
        "postgres",
        "SELECT type, payload, max_attempts, sealed_secret IS NOT NULL FROM public.background_jobs "
        "WHERE type IN ('send_email', 'delete_account') AND (payload->>'template' IS NULL OR "
        "payload->>'template' = 'deletion_status') ORDER BY type",
    )
    assert jobs == [
        ("delete_account", {"deletion_request_id": request_id}, 30, False),
        (
            "send_email",
            {
                "template": "deletion_status",
                "user_id": str(uid[0]),
                "deletion_request_id": request_id,
            },
            5,
            True,
        ),
    ]
    token = ienv.token_from_job_template("deletion_status")
    assert _scan_readable(ienv, _needles(token)) == []
    audited = ienv.db.run(
        "postgres",
        "SELECT details->>'deletion_request_id' FROM public.audit_events "
        "WHERE action = 'privacy.deletion_requested'",
    )
    assert audited == [(request_id,)]


@pytest.mark.sec("SEC-AUTH-12")
def test_deletion_status_takes_the_token_only_in_the_post_body(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, "del2@example.test")
        _request_deletion(ienv, client, csrf)
    token = ienv.token_from_job_template("deletion_status")
    with ienv.client() as anon:
        r = anon.post("/api/v1/me/deletion-status", json={"token": token}, headers=headers())
        assert r.status_code == 200, r.text
        assert r.json() == {"status": "queued"}
        assert r.headers["cache-control"] == "no-store"
        assert r.headers["referrer-policy"] == "no-referrer"
        for unknown in ("A" * 43, "short", ""):
            r = anon.post("/api/v1/me/deletion-status", json={"token": unknown}, headers=headers())
            assert r.status_code == 404, unknown
        assert anon.get(f"/api/v1/me/deletion-status?token={token}").status_code == 405
        assert anon.get(f"/api/v1/me/deletion-status/{token}").status_code == 404
        # JSON only (unauthenticated unsafe endpoint)
        r = anon.post(
            "/api/v1/me/deletion-status",
            content=json.dumps({"token": token}),
            headers={"origin": "http://localhost:5173", "content-type": "text/plain"},
        )
        assert r.status_code == 403


@pytest.mark.sec("SEC-DB-21")
def test_full_deletion_mail_first_then_purge_ledger_and_completed_status(
    ienv: IdentityEnv, tmp_path: Path
) -> None:
    with ienv.client() as client:
        register_and_verify(ienv, client, "del3@example.test", bind_invite=True)
        csrf = login(client, "del3@example.test")
        _seed_user_data(ienv, client, csrf)
        _request_deletion(ienv, client, csrf)
    assert _email_hits(ienv, "del3@example.test") != []  # the scan sees the address before
    token = ienv.token_from_job_template("deletion_status")
    uid, principal = ienv.db.run("postgres", "SELECT id, audit_principal_id FROM public.users")[0]
    outbox = OutboxSender("test")
    ledger = tmp_path / "ledger.jsonl"
    worker = Worker(
        ienv.db.factory("app_worker"),
        build_handlers(
            private_key=ienv.private_key,
            sender=outbox,
            base_url="https://app.test",
            ledger_path=ledger,
        ),
        maintenance_interval=None,
    )
    worker.run_once()  # delivers the mail; the purge job is not yet due (grace)
    deletion_mails = [m for m in outbox.messages if m.subject == "Your account deletion request"]
    assert len(deletion_mails) == 1
    assert deletion_mails[0].link == f"https://app.test/deletion-status#token={token}"
    assert ienv.db.run("postgres", "SELECT count(*) FROM public.users") == [(1,)]
    # after the grace period (moved back as the superuser: a fake clock)
    ienv.db.admin(
        "UPDATE public.deletion_requests SET requested_at = now() - interval '61 minutes'"
    )
    ienv.db.run(  # the owner CLI role may move run_at (worker guard allowlist)
        "app_migrator",
        "UPDATE public.background_jobs SET run_at = now() WHERE type = 'delete_account'",
    )
    worker.run_once()
    for name, entry in USER_OWNED.items():
        column = entry.owner_column or "user_id"
        left = ienv.db.run("postgres", f"SELECT count(*) FROM {name} WHERE {column} = :u", u=uid)
        assert left == [(0,)], name
    # RG5: no column of any table keeps the address (consumed invites included)
    assert _email_hits(ienv, "del3@example.test") == []
    lines = ledger.read_text().splitlines()
    assert len(lines) == 1
    assert (
        json.loads(lines[0])["audit_principal_hash"]
        == hashlib.sha256(str(principal).encode()).hexdigest()
    )
    with ienv.client() as anon:
        r = anon.post("/api/v1/me/deletion-status", json={"token": token}, headers=headers())
        assert r.json() == {"status": "completed"}
        # the account is gone: login fails like an unknown account
        r = anon.post(
            "/api/v1/auth/login",
            json={"email": "del3@example.test", "password": PASSWORD},
            headers=headers(),
        )
        assert r.status_code == 401


# --- EP-PRIV-06 acceptance history -------------------------------------------------------------


def test_policy_acceptance_history_is_own_only(ienv: IdentityEnv) -> None:
    with ienv.client() as a:
        _signed_in(ienv, a, "pa@example.test")
        r = a.get("/api/v1/me/policy-acceptances")
        assert r.status_code == 200, r.text
        items = r.json()["items"]
    assert {i["kind"] for i in items} == {"terms", "privacy"}
    assert all(set(i) == {"kind", "version", "content_hash", "accepted_at"} for i in items)
    with ienv.client() as b:
        _signed_in(ienv, b, "pb@example.test")
        assert len(b.get("/api/v1/me/policy-acceptances").json()["items"]) == 2
    with ienv.client() as anon:
        assert anon.get("/api/v1/me/policy-acceptances").status_code == 401


# --- T21 review fixes (L-2, L-4) -------------------------------------------------------------


def test_concurrent_deletion_requests_give_one_202_and_one_409(
    ienv: IdentityEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """L-2: the second request of a racing pair waits for the first and gets 409, never 500."""
    import threading
    import time

    from app.privacy import service as privacy_service

    with ienv.client() as first:
        csrf = _signed_in(ienv, first, "race@example.test")
        _reauth(first, csrf)
        cookie = str(first.cookies.get("__Host-session"))
        real = privacy_service.repo.user_set_status
        barrier = threading.Barrier(2)
        calls = {"n": 0}
        lock = threading.Lock()

        def racing(*args: object, **kwargs: object) -> object:
            with lock:
                calls["n"] += 1
                me = calls["n"]
            barrier.wait(timeout=30)  # both requests passed the session and policy checks
            if me == 2:
                time.sleep(0.3)  # the first one inserts and holds its transaction open
            result = real(*args, **kwargs)  # type: ignore[arg-type]
            if me == 1:
                time.sleep(0.6)  # keep the first transaction open while the second inserts
            return result

        monkeypatch.setattr(privacy_service.repo, "user_set_status", racing)
        codes: list[int] = []

        def post(client: TestClient) -> None:
            r = client.post(
                "/api/v1/me/deletion", json={"confirm": "DELETE"}, headers=headers(csrf)
            )
            codes.append(r.status_code)

        with ienv.client() as second:
            second.cookies.set("__Host-session", cookie)
            threads = [threading.Thread(target=post, args=(c,)) for c in (first, second)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=60)
    assert sorted(codes) == [202, 409]
    assert ienv.db.run("postgres", "SELECT count(*) FROM public.deletion_requests") == [(1,)]


def test_export_contains_only_the_callers_rows(ienv: IdentityEnv) -> None:
    """L-4: two users with data; each export holds only its own rows."""
    with ienv.client() as a:
        csrf_a = _signed_in(ienv, a, "isoa@example.test")
        _seed_user_data(ienv, a, csrf_a)
        _reauth(a, csrf_a)
        body_a = json.loads(a.get("/api/v1/me/export", headers=SAME).content)
    with ienv.client() as b:
        csrf_b = _signed_in(ienv, b, "isob@example.test")
        r = b.post("/api/v1/me/profile/skills", json={"name": "Rust"}, headers=headers(csrf_b))
        assert r.status_code == 201, r.text
        _reauth(b, csrf_b)
        body_b = json.loads(b.get("/api/v1/me/export", headers=SAME).content)
    assert body_a["account"]["email"] == "isoa@example.test"
    assert body_b["account"]["email"] == "isob@example.test"
    assert [s["name"] for s in body_a["profile"]["skills"]] == ["Python"]
    assert [s["name"] for s in body_b["profile"]["skills"]] == ["Rust"]
    assert body_b["job_states"] == []
    assert body_b["job_reports"] == []
    assert len(body_a["job_reports"]) == 1
    assert "isoa@example.test" not in json.dumps(body_b)
    assert len(body_b["policy_acceptances"]) == 2
