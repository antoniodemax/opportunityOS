from __future__ import annotations

import re
from collections.abc import Callable

from fastapi.testclient import TestClient

from tests.conftest import strong_secret


def test_generates_request_id_when_absent(client: TestClient) -> None:
    response = client.get("/healthz")
    rid = response.headers["X-Request-Id"]
    assert re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{26}", rid)


def test_untrusted_incoming_request_id_is_replaced(client: TestClient) -> None:
    """RG2 M7: without a verified X-Edge-Auth a client id is never echoed or logged."""
    response = client.get(
        "/healthz", headers={"X-Request-Id": "abc-123_DEF-456", "X-Edge-Auth": "guess"}
    )
    assert response.headers["X-Request-Id"] != "abc-123_DEF-456"
    assert re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{26}", response.headers["X-Request-Id"])


def test_echoes_safe_request_id_only_from_the_verified_edge(
    set_env: Callable[..., None],
) -> None:
    secret = strong_secret()
    set_env(TRUSTED_PROXY_SECRET=secret)
    from app.main import create_app

    with TestClient(create_app()) as c:
        ok = c.get("/healthz", headers={"X-Request-Id": "abc-123_DEF-456", "X-Edge-Auth": secret})
        bad = c.get("/healthz", headers={"X-Request-Id": "abc-123_DEF-456", "X-Edge-Auth": "x"})
        unsafe = c.get(
            "/healthz", headers={"X-Request-Id": "has space 1234", "X-Edge-Auth": secret}
        )
    assert ok.headers["X-Request-Id"] == "abc-123_DEF-456"
    assert bad.headers["X-Request-Id"] != "abc-123_DEF-456"
    assert unsafe.headers["X-Request-Id"] != "has space 1234"


def test_replaces_unsafe_incoming_request_id(client: TestClient) -> None:
    for bad in (
        "short",
        "has space in it 123",
        "x" * 200,
        "a\tb-1234567890",
        "<script>alert(1)</s>",
    ):
        response = client.get("/healthz", headers={"X-Request-Id": bad})
        rid = response.headers["X-Request-Id"]
        assert rid != bad
        assert re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{26}", rid)


def test_request_ids_are_unique(client: TestClient) -> None:
    ids = {client.get("/healthz").headers["X-Request-Id"] for _ in range(20)}
    assert len(ids) == 20


def test_error_body_carries_same_request_id(client: TestClient) -> None:
    response = client.get("/nope", headers={"X-Request-Id": "trace-me-0001"})
    assert response.status_code == 404
    rid = response.headers["X-Request-Id"]
    assert rid != "trace-me-0001"
    assert response.json()["error"]["request_id"] == rid
