"""EP-PRIV-01 policy documents: versions, content hashes, rendered-page URLs and the public text
endpoint the SPA renders (FR-PRIV-3; API_SPEC 4). The seeded text is the B-09 DRAFT."""

from __future__ import annotations

import hashlib

from tests.integration.identity.conftest import IdentityEnv


def test_current_policies_carry_hash_and_spa_url(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        r = client.get("/api/v1/policies/current")
    assert r.status_code == 200
    docs = {p["kind"]: p for p in r.json()["policies"]}
    assert set(docs) == {"terms", "privacy"}
    for kind, doc in docs.items():
        assert doc["version"] == "1"
        assert doc["url"] == f"/policies/{kind}/1"
        assert len(doc["content_hash"]) == 64
        assert doc["content_hash"] == doc["content_hash"].lower()


def test_policy_document_text_matches_hash_and_is_labelled_draft(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        current = {p["kind"]: p for p in client.get("/api/v1/policies/current").json()["policies"]}
        for kind in ("terms", "privacy"):
            r = client.get(f"/api/v1/policies/{kind}/1")
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["kind"] == kind
            assert body["version"] == "1"
            assert body["is_current"] is True
            assert body["draft"] is True
            assert "DRAFT, not legal advice" in body["text"]
            assert "B-09" in body["text"]
            assert body["content_hash"] == current[kind]["content_hash"]
            assert hashlib.sha256(body["text"].encode("utf-8")).hexdigest() == body["content_hash"]
            assert r.headers["content-type"].startswith("application/json")


def test_policy_document_unknown_or_malformed_is_not_found(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        assert client.get("/api/v1/policies/terms/2").status_code == 404
        assert client.get("/api/v1/policies/cookies/1").status_code in (404, 422)
        assert client.get("/api/v1/policies/terms/..%2f..%2fetc").status_code in (404, 422)
        assert client.get("/api/v1/policies/terms/1;rm").status_code in (404, 422)


def test_policy_document_is_public_no_session_needed(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        client.cookies.clear()
        assert client.get("/api/v1/policies/privacy/1").status_code == 200


def test_meta_features_lists_policy_versions_and_enabled_sources(ienv: IdentityEnv) -> None:
    with ienv.client() as client:
        body = client.get("/api/v1/meta/features").json()
    assert body["policy_versions"] == {"terms": "1", "privacy": "1"}
    assert body["sources"] == []  # Jobicy is seeded disabled (D-001)
    ienv.db.run(
        "app_migrator",
        "UPDATE public.sources SET owner_decision = 'approved', terms_reviewed_on = "
        "DATE '2026-10-12', enabled = true WHERE key = 'jobicy'",
    )
    with ienv.client() as client:
        assert client.get("/api/v1/meta/features").json()["sources"] == ["jobicy"]
