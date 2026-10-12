"""Identity end to end on a real database (P1-T09, P1-T10; ROADMAP exit-4 auth items).

Named tests map to: enumeration (SEC-AUTH-10), token expiry/single use, session invalidation
on logout/reset (SEC-SES-02, SEC-SES-06), CSRF rejection (API_SPEC 1.3), rate limits (SEC-RL),
tokens never at rest in readable form (SEC-DB-17), cookie attributes (ADR 0003).
"""

from __future__ import annotations

import uuid

import pytest
from app.email.outbox import OutboxSender
from app.identity.passwords import PasswordHasher
from app.worker.handlers import build_handlers
from app.worker.loop import Worker
from fastapi.testclient import TestClient

from tests.integration.conftest import add_user
from tests.integration.identity.conftest import (
    ORIGIN,
    PASSWORD,
    IdentityEnv,
    headers,
    login,
    register_and_verify,
)


def _register(client: TestClient, email: str, invite: str | None) -> tuple[int, bytes]:
    body: dict[str, object] = {
        "email": email,
        "password": PASSWORD,
        "terms_version": "1",
        "privacy_version": "1",
    }
    if invite is not None:
        body["invite_code"] = invite
    r = client.post("/api/v1/auth/register", json=body, headers=headers())
    return r.status_code, r.content


def _user_count(ienv: IdentityEnv) -> int:
    return int(ienv.db.run("postgres", "SELECT count(*) FROM public.users")[0][0])


# --- Registration, verification, login, logout ---------------------------------------------------


@pytest.mark.sec("SEC-SES-02")
def test_register_verify_login_session_logout_and_replay(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        register_and_verify(ienv, client, "alice@example.test")
        r = client.post(
            "/api/v1/auth/login",
            json={"email": "Alice@Example.test", "password": PASSWORD},
            headers=headers(),
        )
        assert r.status_code == 200, r.text
        cookie = r.headers["set-cookie"]
        assert cookie.startswith("__Host-session=")
        for attr in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"):
            assert attr.lower() in cookie.lower()
        assert "domain=" not in cookie.lower()
        body = r.json()
        assert body["email_verified"] is True
        assert body["user"]["email"] == "alice@example.test"
        csrf = body["csrf_token"]

        assert client.get("/api/v1/auth/session").status_code == 200
        # logout without the CSRF token is refused; with it, it succeeds
        r = client.post("/api/v1/auth/logout", headers=headers())
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "CSRF_FAILED"
        stolen = client.cookies.get("__Host-session")
        r = client.post("/api/v1/auth/logout", headers=headers(csrf))
        assert r.status_code == 204
    # replaying the old cookie: 401, and the row is kept with revoked_at set
    with ienv.client() as replay:
        replay.cookies.set("__Host-session", str(stolen))
        r = replay.get("/api/v1/auth/session")
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "SESSION_EXPIRED"
    rows = ienv.db.run("postgres", "SELECT revoked_at IS NOT NULL FROM public.sessions")
    assert rows == [(True,)]


@pytest.mark.sec("SEC-AUTH-10")
def test_registration_responses_are_identical_and_only_a_valid_invite_creates(
    ienv: IdentityEnv,
) -> None:
    with ienv.client() as client:
        valid = ienv.invite()
        outcomes = [
            _register(client, "nobody@example.test", None),
            _register(client, "nobody2@example.test", "A" * 22),
            _register(client, "bob@example.test", valid),
            _register(client, "bob@example.test", ienv.invite()),  # exists
            _register(client, "carol@example.test", valid),  # consumed invite
            _register(client, "dave@example.test", ienv.invite("someone@example.test")),
        ]
    assert set(outcomes) == {(202, b'{"status":"check_your_email"}')}
    assert _user_count(ienv) == 1
    jobs = ienv.db.run(
        "app_worker", "SELECT payload->>'template' FROM public.background_jobs ORDER BY created_at"
    )
    assert [j[0] for j in jobs] == ["verify_email", "account_exists_notice"]


def test_closed_mode_creates_nothing(ienv: IdentityEnv) -> None:
    ienv.db.admin("UPDATE public.system_settings SET registration_mode = 'closed'")
    with ienv.client() as client:
        assert _register(client, "eve@example.test", ienv.invite())[0] == 202
    assert _user_count(ienv) == 0


def test_every_registration_branch_hashes_once(
    ienv: IdentityEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Equal work (SEC-AUTH-10): one Argon2 hash per request in every branch."""
    hasher: PasswordHasher = ienv.app.state.identity.hasher
    calls: list[int] = []
    original = hasher.hash
    monkeypatch.setattr(hasher, "hash", lambda pw: calls.append(1) or original(pw))
    with ienv.client() as client:
        _register(client, "f1@example.test", None)
        _register(client, "f2@example.test", "B" * 22)
        _register(client, "f3@example.test", ienv.invite())
        _register(client, "f3@example.test", ienv.invite())  # exists
    assert len(calls) == 4


def test_password_policy_and_policy_versions(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        r = client.post(
            "/api/v1/auth/register",
            json={
                "email": "g@example.test",
                "password": "short",
                "terms_version": "1",
                "privacy_version": "1",
            },
            headers=headers(),
        )
        assert r.status_code == 422
        r = client.post(
            "/api/v1/auth/register",
            json={
                "email": "g@example.test",
                "password": "passwordpassword",
                "terms_version": "1",
                "privacy_version": "1",
            },
            headers=headers(),
        )
        assert r.status_code == 422
        r = client.post(
            "/api/v1/auth/register",
            json={
                "email": "g@example.test",
                "password": PASSWORD,
                "terms_version": "0",
                "privacy_version": "1",
            },
            headers=headers(),
        )
        assert r.status_code == 422


def test_verification_token_single_use_and_generic_400(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        _register(client, "h@example.test", ienv.invite())
        token = ienv.token_from_latest_job()
        ok = client.post("/api/v1/auth/verify-email", json={"token": token}, headers=headers())
        again = client.post("/api/v1/auth/verify-email", json={"token": token}, headers=headers())
        bogus = client.post("/api/v1/auth/verify-email", json={"token": "x"}, headers=headers())
    assert ok.status_code == 204
    assert again.status_code == bogus.status_code == 400
    assert again.json()["error"]["code"] == bogus.json()["error"]["code"] == "BAD_REQUEST"


def test_expired_verification_token_is_rejected(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        _register(client, "i@example.test", ienv.invite())
        token = ienv.token_from_latest_job()
        ienv.db.admin("UPDATE public.one_time_tokens SET expires_at = now() - interval '1 second'")
        r = client.post("/api/v1/auth/verify-email", json={"token": token}, headers=headers())
    assert r.status_code == 400


# --- Login failures, rate limits -----------------------------------------------------------------


def test_login_failures_are_uniform(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        register_and_verify(ienv, client, "j@example.test")
        add_user(ienv.db, email="suspended@example.test", status="suspended")
        results = [
            client.post("/api/v1/auth/login", json={"email": e, "password": p}, headers=headers())
            for e, p in (
                ("unknown@example.test", PASSWORD),
                ("j@example.test", "wrong password 123"),
                ("suspended@example.test", PASSWORD),
            )
        ]

    def shape(r: object) -> tuple[int, str, str]:
        body = r.json()["error"]  # type: ignore[attr-defined]
        return r.status_code, body["code"], body["message"]  # type: ignore[attr-defined]

    assert {shape(r) for r in results} == {shape(results[0])}
    assert results[0].json()["error"]["code"] == "INVALID_CREDENTIALS"
    events = ienv.db.run("app_worker", "SELECT event FROM public.auth_failure_events")
    assert sorted(e[0] for e in events) == ["login_failed"] * 3


@pytest.mark.sec("SEC-RL-06")
def test_login_rate_limit_keyed_on_submitted_email(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        codes = [
            client.post(
                "/api/v1/auth/login",
                json={"email": "nobody@example.test", "password": "x" * 12},
                headers=headers(),
            )
            for _ in range(6)
        ]
    assert [r.status_code for r in codes] == [401] * 5 + [429]
    assert int(codes[-1].headers["retry-after"]) > 0
    # no raw email anywhere in the bucket table (HMAC keys only)
    dump = ienv.db.run("postgres", "SELECT scope, key_hash::text FROM public.rate_limit_buckets")
    assert dump
    assert all("nobody" not in str(row) for row in dump)


# --- CSRF ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "hdrs",
    [
        {"content-type": "application/json"},  # no Origin/Referer
        {"content-type": "application/json", "origin": "null"},
        {"content-type": "application/json", "origin": "https://evil.example"},
        {"content-type": "application/json", "origin": ORIGIN, "sec-fetch-site": "cross-site"},
        {"content-type": "application/x-www-form-urlencoded", "origin": ORIGIN},
        {"content-type": "text/plain", "origin": ORIGIN},
    ],
    ids=["missing", "null", "foreign", "fetch-metadata", "form", "text-plain"],
)
def test_csrf_rejections_on_unauthenticated_unsafe_routes(
    ienv: IdentityEnv, hdrs: dict[str, str]
) -> None:
    with ienv.client() as client:
        r = client.post(
            "/api/v1/auth/login",
            content=b'{"email":"a@example.test","password":"xxxxxxxxxxxx"}',
            headers=hdrs,
        )
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "CSRF_FAILED"


def test_csrf_rejections_on_authenticated_routes(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        register_and_verify(ienv, client, "k@example.test")
        csrf = login(client, "k@example.test")
        wrong = client.post("/api/v1/auth/logout", headers=headers("0" * 64))
        cross = client.post("/api/v1/auth/logout", headers=headers(csrf, "https://evil.example"))
        ok = client.post("/api/v1/auth/logout", headers=headers(csrf))
    assert wrong.status_code == cross.status_code == 403
    assert ok.status_code == 204


# --- Reset, reauth, password change --------------------------------------------------------------


@pytest.mark.sec("SEC-SES-06")
def test_password_reset_revokes_sessions_and_is_single_use(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        register_and_verify(ienv, client, "l@example.test")
        login(client, "l@example.test")
        r = client.post(
            "/api/v1/auth/password/forgot", json={"email": "l@example.test"}, headers=headers()
        )
        unknown = client.post(
            "/api/v1/auth/password/forgot", json={"email": "zz@example.test"}, headers=headers()
        )
        assert r.status_code == unknown.status_code == 202
        assert r.content == unknown.content
        # the unknown email also enqueued a job (equal work); the known one is the earlier row
        jobs = ienv.db.run(
            "app_worker",
            "SELECT id FROM public.background_jobs WHERE payload->>'template' = 'reset_password' "
            "ORDER BY created_at",
        )
        assert len(jobs) == 2
        # the newest job belongs to the unknown address; open the known one explicitly
        token = _token_of(ienv, jobs[0][0])
        new_pw = "a different long passphrase 9"
        r = client.post(
            "/api/v1/auth/password/reset",
            json={"token": token, "new_password": new_pw},
            headers=headers(),
        )
        assert r.status_code == 204
        assert client.get("/api/v1/auth/session").status_code == 401  # old session revoked
        again = client.post(
            "/api/v1/auth/password/reset",
            json={"token": token, "new_password": new_pw},
            headers=headers(),
        )
        assert again.status_code == 400
        old = client.post(
            "/api/v1/auth/login",
            json={"email": "l@example.test", "password": PASSWORD},
            headers=headers(),
        )
        assert old.status_code == 401
        login(client, "l@example.test", new_pw)


def _token_of(ienv: IdentityEnv, job_id: uuid.UUID) -> str:
    from app.email.seal import open_sealed

    row = ienv.db.run(
        "app_worker",
        "SELECT payload, sealed_secret, created_at FROM public.background_jobs WHERE id = :i",
        i=job_id,
    )[0]
    opened = open_sealed(
        ienv.private_key,
        bytes(row[1]),
        job_id=job_id,
        template=str(row[0]["template"]),
        user_id=None,
        created_at=row[2],
    )
    assert opened.token is not None
    return opened.token


def test_reauth_gates_password_change_and_rotates_the_session(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        register_and_verify(ienv, client, "m@example.test")
        csrf = login(client, "m@example.test")
        new_pw = "yet another passphrase 42"
        r = client.post("/api/v1/me/password", json={"new_password": new_pw}, headers=headers(csrf))
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "REAUTH_REQUIRED"
        bad = client.post(
            "/api/v1/auth/reauth", json={"password": "nope nope nope"}, headers=headers(csrf)
        )
        assert bad.status_code == 401
        ok = client.post("/api/v1/auth/reauth", json={"password": PASSWORD}, headers=headers(csrf))
        assert ok.status_code == 204
        r = client.post("/api/v1/me/password", json={"new_password": new_pw}, headers=headers(csrf))
        assert r.status_code == 204, r.text
        # the response carries a NEW session cookie; the old session id is revoked
        session = client.get("/api/v1/auth/session")
        assert session.status_code == 200
    live = ienv.db.run("postgres", "SELECT count(*) FROM public.sessions WHERE revoked_at IS NULL")
    assert live == [(1,)]


def test_policy_acceptance_endpoints(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        r = client.get("/api/v1/policies/current")
        assert r.status_code == 200
        assert {(p["kind"], p["version"]) for p in r.json()["policies"]} == {
            ("terms", "1"),
            ("privacy", "1"),
        }
        register_and_verify(ienv, client, "n@example.test")
        csrf = login(client, "n@example.test")
        r = client.post(
            "/api/v1/me/policy-acceptances",
            json={"terms_version": "1", "privacy_version": "1"},
            headers=headers(csrf),
        )
        assert r.status_code == 204


# --- Worker delivery and secrets at rest ---------------------------------------------------------


def _scan_readable(ienv: IdentityEnv, needles: list[str]) -> list[str]:
    """Every column of every table app_api/app_worker can read, as text, searched for needles."""
    hits: list[str] = []
    for role in ("app_api", "app_worker"):
        tables = ienv.db.run(
            role,
            "SELECT c.relname FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n "
            "ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind = 'r'",
        )
        for (table,) in tables:
            cols = ienv.db.run(
                role,
                "SELECT a.attname FROM pg_catalog.pg_attribute a WHERE a.attrelid = "
                "CAST(:t AS regclass) AND a.attnum > 0 AND NOT a.attisdropped "
                "AND pg_catalog.has_column_privilege(a.attrelid, a.attnum, 'SELECT')",
                t=f"public.{table}",
            )
            for (col,) in cols:
                values = ienv.db.run(role, f'SELECT "{col}"::text FROM public."{table}"')
                for (value,) in values:
                    text_value = str(value or "")
                    for needle in needles:
                        if needle and needle in text_value:
                            hits.append(f"{role}:{table}.{col}")
    return hits


def _needles(token: str) -> list[str]:
    import base64

    raw = base64.urlsafe_b64decode(token + "=")
    return [token, raw.hex(), base64.b64encode(raw).decode(), f"#token={token}"]


@pytest.mark.sec("SEC-DB-17")
def test_no_raw_token_or_link_readable_before_or_after_delivery(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        _register(client, "o@example.test", ienv.invite())
        t1 = ienv.token_from_latest_job()
        client.post(
            "/api/v1/auth/resend-verification", json={"email": "o@example.test"}, headers=headers()
        )
        t2 = ienv.token_from_latest_job()
        client.post(
            "/api/v1/auth/password/forgot", json={"email": "o@example.test"}, headers=headers()
        )
        t3 = ienv.token_from_latest_job()
    needles = [n for t in (t1, t2, t3) for n in _needles(t)]
    assert _scan_readable(ienv, needles) == []  # queued rows
    outbox = OutboxSender("test")
    worker = Worker(
        ienv.db.factory("app_worker"),
        build_handlers(private_key=ienv.private_key, sender=outbox, base_url="https://app.test"),
        maintenance_interval=None,
    )
    worker.run_once()
    statuses = ienv.db.run(
        "app_worker", "SELECT status, sealed_secret IS NULL FROM public.background_jobs"
    )
    assert statuses
    assert all(s == ("succeeded", True) for s in statuses)
    assert _scan_readable(ienv, needles) == []  # terminal rows
    # verification mail for the unverified account; the reset mail; links carry the fragment
    links = [m.link for m in outbox.messages]
    assert links
    assert all(link and "#token=" in link and "?" not in link for link in links)
    assert len(outbox.messages) == 3


@pytest.mark.sec("SEC-DB-17")
def test_ciphertext_copied_into_another_row_is_refused(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        _register(client, "p@example.test", ienv.invite())
    _job_id, _t, _p, sealed = ienv.latest_job()
    other = uuid.uuid4()
    with ienv.db.conn("app_api") as conn, conn.begin():
        from sqlalchemy import text

        conn.execute(
            text(
                "INSERT INTO public.background_jobs (id, type, payload, sealed_secret) "
                "VALUES (:id, 'send_email', CAST(:p AS jsonb), :s)"
            ),
            {"id": other, "p": '{"template":"verify_email","user_id":null}', "s": sealed},
        )
    outbox = OutboxSender("test")
    worker = Worker(
        ienv.db.factory("app_worker"),
        build_handlers(private_key=ienv.private_key, sender=outbox, base_url="https://app.test"),
        maintenance_interval=None,
    )
    worker.run_once()
    row = ienv.db.run(
        "app_worker",
        "SELECT status, sealed_secret IS NULL, last_error FROM public.background_jobs "
        "WHERE id = :i",
        i=other,
    )[0]
    assert row[0] == "dead"
    assert row[1] is True
    assert len(outbox.messages) == 1  # only the genuine job was delivered


# --- RG2 fixes --------------------------------------------------------------------------------


def _buckets(ienv: IdentityEnv, scope: str) -> int:
    rows = ienv.db.run(
        "postgres",
        "SELECT COALESCE(sum(count), 0) FROM public.rate_limit_buckets WHERE scope = :s",
        s=scope,
    )
    return int(rows[0][0])


def test_uninvited_request_for_an_existing_email_sends_no_notice(ienv: IdentityEnv) -> None:
    """RG2 L1: invite is checked before existence; the response stays identical."""
    with ienv.client() as client:
        first = _register(client, "q@example.test", ienv.invite())
        none = _register(client, "q@example.test", None)
        bad = _register(client, "q@example.test", "C" * 22)
    assert first == none == bad
    jobs = ienv.db.run("app_worker", "SELECT payload->>'template' FROM public.background_jobs")
    assert [j[0] for j in jobs] == ["verify_email"]


def test_malformed_tokens_are_400_and_uncounted_well_formed_invalid_are_counted(
    ienv: IdentityEnv,
) -> None:
    """RG2 M2."""
    from app.identity.tokens import new_token

    with ienv.client() as client:
        for bad in ("x", "a" * 42, "!" * 43):
            r = client.post("/api/v1/auth/verify-email", json={"token": bad}, headers=headers())
            assert r.status_code == 400
        r = client.post(
            "/api/v1/auth/password/reset",
            json={"token": "x", "new_password": "a long new passphrase 1"},
            headers=headers(),
        )
        assert r.status_code == 400
        assert _buckets(ienv, "auth_verify_reset_global") == 0
        for _ in range(2):
            r = client.post(
                "/api/v1/auth/verify-email", json={"token": new_token()[0]}, headers=headers()
            )
            assert r.status_code == 400
        r = client.post(
            "/api/v1/auth/password/reset",
            json={"token": new_token()[0], "new_password": "a long new passphrase 1"},
            headers=headers(),
        )
        assert r.status_code == 400
    assert _buckets(ienv, "auth_verify_reset_global") == 3


def test_reauth_counts_failures_only(ienv: IdentityEnv) -> None:
    """RG2 M1: five successful reauths after login are not limited."""
    with ienv.client() as client:
        register_and_verify(ienv, client, "s@example.test")
        csrf = login(client, "s@example.test")
        for _ in range(6):
            r = client.post(
                "/api/v1/auth/reauth", json={"password": PASSWORD}, headers=headers(csrf)
            )
            assert r.status_code == 204, r.text


def test_reauth_failures_over_the_limit_revoke_the_session(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        register_and_verify(ienv, client, "t@example.test")
        csrf = login(client, "t@example.test")  # 1 login attempt on the shared key
        codes = [
            client.post(
                "/api/v1/auth/reauth", json={"password": "wrong wrong wrong"}, headers=headers(csrf)
            ).status_code
            for _ in range(5)
        ]
        assert codes == [401, 401, 401, 401, 429]
        assert client.get("/api/v1/auth/session").status_code == 401


def test_global_auth_ceiling_counts_when_ip_limits_are_off(ienv: IdentityEnv) -> None:
    """RG2 M3: no verified edge header -> login/register/forgot/resend share one ceiling."""
    with ienv.client() as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "u@example.test", "password": "x" * 12},
            headers=headers(),
        )
        client.post(
            "/api/v1/auth/password/forgot", json={"email": "u@example.test"}, headers=headers()
        )
        client.post(
            "/api/v1/auth/resend-verification", json={"email": "u@example.test"}, headers=headers()
        )
        _register(client, "u@example.test", None)
    assert _buckets(ienv, "auth_login_global") == 4


@pytest.mark.parametrize("email", ["a\u0000@example.test", "a@exa\u0007mple.test", "a b@x.test"])
@pytest.mark.parametrize(
    "route", ["/auth/login", "/auth/password/forgot", "/auth/resend-verification"]
)
def test_control_characters_in_email_are_422(ienv: IdentityEnv, email: str, route: str) -> None:
    """RG2 M5."""
    payload: dict[str, str] = {"email": email}
    if route == "/auth/login":
        payload["password"] = "x" * 12
    with ienv.client() as client:
        r = client.post(f"/api/v1{route}", json=payload, headers=headers())
    assert r.status_code == 422
    assert _buckets(ienv, "auth_login_email") + _buckets(ienv, "auth_login_global") == 0


def test_cross_origin_request_never_reaches_the_session_lookup(
    ienv: IdentityEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RG2 L6: the origin check runs before resolve_context / session_touch."""
    import app.identity.sessions as sessions_mod

    with ienv.client() as client:
        register_and_verify(ienv, client, "v@example.test")
        csrf = login(client, "v@example.test")
        called: list[int] = []
        original = sessions_mod.resolve_context
        monkeypatch.setattr(
            sessions_mod, "resolve_context", lambda req: called.append(1) or original(req)
        )
        r = client.post("/api/v1/auth/logout", headers=headers(csrf, "https://evil.example"))
        assert r.status_code == 403
        assert called == []
        ok = client.post("/api/v1/auth/logout", headers=headers(csrf))
        assert ok.status_code == 204
        assert called == [1]


def test_login_revokes_a_presented_session(ienv: IdentityEnv) -> None:
    """RG2 L7."""
    with ienv.client() as client:
        register_and_verify(ienv, client, "w@example.test")
        login(client, "w@example.test")
        old = client.cookies.get("__Host-session")
        login(client, "w@example.test")
    rows = ienv.db.run("postgres", "SELECT count(*), count(revoked_at) FROM public.sessions")
    assert rows == [(2, 1)]
    with ienv.client() as replay:
        replay.cookies.set("__Host-session", str(old))
        assert replay.get("/api/v1/auth/session").status_code == 401


def test_cli_invite_and_gate_key_writes_are_audited(ienv: IdentityEnv) -> None:
    """RG2 L2: owner-CLI writes land in the system audit chain via audit_append_cli."""
    from app.cli import gate_key_retire, gate_key_rotate
    from sqlalchemy import create_engine, pool

    ienv.invite()
    engine = create_engine(ienv.db.url("app_migrator"), poolclass=pool.NullPool)
    try:
        spec = gate_key_rotate(engine)
        gate_key_retire(engine, int(spec.split(":")[0]))
    finally:
        engine.dispose()
    rows = ienv.db.run(
        "app_api", "SELECT action FROM public.audit_events WHERE scope = 'system' ORDER BY seq"
    )
    assert [r[0] for r in rows] == [
        "admin.invite_created",
        "admin.gate_key_rotated",
        "admin.gate_key_retired",
    ]


def test_meta_features_registration_mode_comes_from_the_database(ienv: IdentityEnv) -> None:
    """RG2 L4."""
    with ienv.client() as client:
        assert client.get("/api/v1/meta/features").json()["registration_mode"] == "invite_only"
        ienv.db.admin("UPDATE public.system_settings SET registration_mode = 'closed'")
        assert client.get("/api/v1/meta/features").json()["registration_mode"] == "closed"
