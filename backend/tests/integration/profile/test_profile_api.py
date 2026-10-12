"""Profile API end to end on a real database (P1-T12; API_SPEC EP-PROF-01..06, FR-PROF-1..4).

Response shapes are the ones the SPA decodes (src/api/profile.ts): EP-PROF-01/02
``{preferences, counts, completeness:{missing:[{field, impact}]}, profile_revision}``,
EP-PROF-03 a bare array, EP-PROF-04/05 the saved fact, EP-PROF-06 ``204``.
"""

from __future__ import annotations

import uuid

import pytest
from app.platform.tenancy import RequestContext, TenantScope, scoped_transaction
from app.profile import repo
from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.integration.identity.conftest import (
    IdentityEnv,
    headers,
    login,
    register_and_verify,
)

API = "/api/v1/me/profile"


def _signed_in(ienv: IdentityEnv, client: TestClient, email: str) -> str:
    register_and_verify(ienv, client, email)
    return login(client, email)


def _user_id(ienv: IdentityEnv, email: str) -> uuid.UUID:
    return uuid.UUID(
        str(
            ienv.db.run(
                "postgres", "SELECT id FROM public.users WHERE email_normalized = :e", e=email
            )[0][0]
        )
    )


def _revision(ienv: IdentityEnv, email: str) -> int:
    return int(
        ienv.db.run(
            "postgres",
            "SELECT profile_revision FROM public.users WHERE email_normalized = :e",
            e=email,
        )[0][0]
    )


def test_get_profile_for_a_new_user_returns_defaults_counts_and_missing(
    ienv: IdentityEnv,
) -> None:
    with ienv.client() as client:
        _signed_in(ienv, client, "p1@example.test")
        r = client.get(API)
        assert r.status_code == 200, r.text
        assert r.headers["cache-control"] == "no-store"
        body = r.json()
        assert set(body) == {"preferences", "counts", "completeness", "profile_revision"}
        assert body["preferences"]["languages"] == []
        assert body["preferences"]["seniority"] is None
        assert body["counts"] == {
            "skills": 0,
            "experiences": 0,
            "educations": 0,
            "projects": 0,
            "credentials": 0,
            "links": 0,
        }
        missing = body["completeness"]["missing"]
        assert {"field", "impact"} == set(missing[0])
        assert "skills" in [m["field"] for m in missing]
        assert body["profile_revision"] == 0


def test_patch_preferences_partial_update_null_clears_and_bumps_revision(
    ienv: IdentityEnv,
) -> None:
    email = "p2@example.test"
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, email)
        r = client.patch(
            API,
            json={
                "headline": "Backend engineer",
                "seniority": "senior",
                "salary_min": 5000,
                "salary_max": 9000,
                "salary_currency": "EUR",
                "salary_period": "month",
                "languages": ["English", "Swahili"],
                "target_countries": ["DE", "NL"],
            },
            headers=headers(csrf),
        )
        assert r.status_code == 200, r.text
        prefs = r.json()["preferences"]
        assert prefs["headline"] == "Backend engineer"
        assert prefs["languages"] == ["English", "Swahili"]
        assert float(prefs["salary_min"]) == 5000
        assert r.json()["profile_revision"] == 1
        assert _revision(ienv, email) == 1

        r = client.patch(API, json={"headline": None}, headers=headers(csrf))
        assert r.status_code == 200, r.text
        prefs = r.json()["preferences"]
        assert prefs["headline"] is None
        assert prefs["seniority"] == "senior"  # untouched
        assert _revision(ienv, email) == 2

        # salary without currency+period is refused, nothing changes (no conversion)
        r = client.patch(
            API, json={"salary_currency": None, "salary_period": None}, headers=headers(csrf)
        )
        assert r.status_code == 422
        assert r.json()["error"]["code"] == "VALIDATION_ERROR"
        assert _revision(ienv, email) == 2

        # extra fields are rejected
        r = client.patch(API, json={"profile_revision": 99}, headers=headers(csrf))
        assert r.status_code == 422
        # CSRF still enforced on the verified route
        assert client.patch(API, json={"headline": "x"}, headers=headers()).status_code == 403


def test_fact_crud_round_trip_and_revision(ienv: IdentityEnv) -> None:
    email = "p3@example.test"
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, email)
        r = client.post(
            f"{API}/skills", json={"name": "Python", "years": 4.5}, headers=headers(csrf)
        )
        assert r.status_code == 201, r.text
        fact = r.json()
        assert fact["source"] == "user_entered"
        assert fact["name"] == "Python"
        assert float(fact["years"]) == 4.5
        fid = fact["id"]
        assert _revision(ienv, email) == 1

        r = client.get(f"{API}/skills")
        assert r.status_code == 200
        assert isinstance(r.json(), list)
        assert [f["id"] for f in r.json()] == [fid]

        r = client.patch(f"{API}/skills/{fid}", json={"level": "expert"}, headers=headers(csrf))
        assert r.status_code == 200, r.text
        assert r.json()["level"] == "expert"
        assert r.json()["name"] == "Python"
        assert _revision(ienv, email) == 2

        # duplicate skill name (case-insensitive) -> 409
        r = client.post(f"{API}/skills", json={"name": "python"}, headers=headers(csrf))
        assert r.status_code == 409

        assert client.get(API).json()["counts"]["skills"] == 1

        r = client.delete(f"{API}/skills/{fid}", headers=headers(csrf))
        assert r.status_code == 204
        assert client.get(f"{API}/skills").json() == []
        assert _revision(ienv, email) == 3
        assert client.delete(f"{API}/skills/{fid}", headers=headers(csrf)).status_code == 404


@pytest.mark.parametrize(
    ("collection", "body"),
    [
        (
            "experiences",
            {"title": "Dev", "company": "Acme", "start_date": "2020-01-01", "end_date": None},
        ),
        ("educations", {"institution": "Uni", "credential": "BSc", "field": "CS"}),
        ("projects", {"name": "OOS", "url": "https://example.com", "skills": ["Go"]}),
        ("credentials", {"name": "CKA", "issuer": "CNCF", "issued_on": "2024-01-01"}),
        ("links", {"label": "GitHub", "url": "https://github.com/example"}),
    ],
)
def test_every_collection_creates_and_lists(
    ienv: IdentityEnv, collection: str, body: dict[str, object]
) -> None:
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, f"{collection}@example.test")
        r = client.post(f"{API}/{collection}", json=body, headers=headers(csrf))
        assert r.status_code == 201, r.text
        saved = r.json()
        for key, value in body.items():
            assert saved[key] == value
        assert [f["id"] for f in client.get(f"{API}/{collection}").json()] == [saved["id"]]


def test_source_cannot_be_set_and_urls_must_be_http(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, "p4@example.test")
        r = client.post(
            f"{API}/skills",
            json={"name": "Go", "source": "confirmed_from_extraction"},
            headers=headers(csrf),
        )
        assert r.status_code == 422
        r = client.post(
            f"{API}/links", json={"label": "x", "url": "javascript:alert(1)"}, headers=headers(csrf)
        )
        assert r.status_code == 422
        assert client.get(f"{API}/nonsense").status_code == 404


def test_other_users_fact_ids_are_404_identical_to_unknown_ids(ienv: IdentityEnv) -> None:
    with ienv.client() as alice:
        csrf_a = _signed_in(ienv, alice, "alice-p@example.test")
        fid = alice.post(
            f"{API}/links", json={"label": "a", "url": "https://a.example"}, headers=headers(csrf_a)
        ).json()["id"]
    with ienv.client() as bob:
        csrf_b = _signed_in(ienv, bob, "bob-p@example.test")
        unknown = str(uuid.uuid4())
        for target in (fid, unknown):
            r1 = bob.patch(f"{API}/links/{target}", json={"label": "b"}, headers=headers(csrf_b))
            r2 = bob.delete(f"{API}/links/{target}", headers=headers(csrf_b))
            assert (r1.status_code, r2.status_code) == (404, 404)
            assert r1.json()["error"]["code"] == r2.json()["error"]["code"] == "NOT_FOUND"
        assert bob.get(f"{API}/links").json() == []
    rows = ienv.db.run("postgres", "SELECT label FROM public.profile_links WHERE id = :i", i=fid)
    assert rows == [("a",)]


def test_unverified_user_gets_403(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        code = ienv.invite()
        r = client.post(
            "/api/v1/auth/register",
            json={
                "email": "unverified-p@example.test",
                "password": "correct horse battery 7",
                "terms_version": "1",
                "privacy_version": "1",
                "invite_code": code,
            },
            headers=headers(),
        )
        assert r.status_code == 202
        login(client, "unverified-p@example.test")
        r = client.get(API)
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"
        assert client.get(f"{API}/skills").status_code == 403


def test_anonymous_gets_401(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        assert client.get(API).status_code == 401
        assert client.get(f"{API}/skills").status_code == 401


def test_collection_cap_is_enforced(ienv: IdentityEnv, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.profile import service

    monkeypatch.setitem(service.CAPS, "links", 2)
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, "cap@example.test")
        for i in range(2):
            r = client.post(
                f"{API}/links",
                json={"label": str(i), "url": f"https://{i}.example"},
                headers=headers(csrf),
            )
            assert r.status_code == 201
        r = client.post(
            f"{API}/links", json={"label": "x", "url": "https://x.example"}, headers=headers(csrf)
        )
        assert r.status_code == 422
        assert r.json()["error"]["details"][0]["code"] == "collection_cap_reached"


# --- Matching input view (FR-PROF-3.2) ----------------------------------------------------------


def _scope(user_id: uuid.UUID) -> TenantScope:
    return TenantScope.of(
        RequestContext(
            user_id=user_id,
            role="user",
            session_id=uuid.uuid4(),
            email_verified=True,
            reauth_at=None,
        )
    )


def test_confirmed_facts_excludes_unconfirmed_extracted_facts(ienv: IdentityEnv) -> None:
    email = "facts@example.test"
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, email)
        for name in ("Python", "SQL"):
            assert (
                client.post(f"{API}/skills", json={"name": name}, headers=headers(csrf)).status_code
                == 201
            )
        client.patch(
            API, json={"seniority": "mid", "languages": ["English"]}, headers=headers(csrf)
        )
    uid = _user_id(ienv, email)
    # A resume-extracted (unconfirmed) and a confirmed-from-extraction row, as Phase 2 would
    # write them (app_migrator under the user's context).
    with ienv.db.conn("app_migrator") as conn, conn.begin():
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(uid)})
        for name, source in (("Rust", "resume_extracted"), ("Kotlin", "confirmed_from_extraction")):
            conn.execute(
                text(
                    "INSERT INTO public.profile_skills (id, user_id, name, source) "
                    "VALUES (:i, :u, :n, :s)"
                ),
                {"i": uuid.uuid4(), "u": uid, "n": name, "s": source},
            )
    scope = _scope(uid)
    with scoped_transaction(ienv.db.factory("app_api"), scope) as session:
        snapshot = repo.confirmed_facts(session, scope)
    assert sorted(s.name for s in snapshot.skills) == ["Kotlin", "Python", "SQL"]
    assert snapshot.seniority == "mid"
    assert snapshot.languages == ("English",)


def test_export_and_delete_hooks(ienv: IdentityEnv) -> None:
    from app.profile import service

    email = "hooks@example.test"
    with ienv.client() as client:
        csrf = _signed_in(ienv, client, email)
        client.post(f"{API}/skills", json={"name": "Go"}, headers=headers(csrf))
        client.patch(API, json={"headline": "H"}, headers=headers(csrf))
    scope = _scope(_user_id(ienv, email))
    factory = ienv.db.factory("app_api")
    with scoped_transaction(factory, scope) as session:
        exported = service.export_user_data(session, scope)
    assert exported["preferences"]["headline"] == "H"
    assert [s["name"] for s in exported["skills"]] == ["Go"]
    with scoped_transaction(factory, scope) as session:
        service.delete_user_data(session, scope)
    with scoped_transaction(factory, scope) as session:
        after = service.export_user_data(session, scope)
    assert after["skills"] == []
    assert after["preferences"]["headline"] is None
