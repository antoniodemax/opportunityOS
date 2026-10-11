from __future__ import annotations

import re

from fastapi.testclient import TestClient


def test_generates_request_id_when_absent(client: TestClient) -> None:
    response = client.get("/healthz")
    rid = response.headers["X-Request-Id"]
    assert re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{26}", rid)


def test_echoes_safe_incoming_request_id(client: TestClient) -> None:
    response = client.get("/healthz", headers={"X-Request-Id": "abc-123_DEF-456"})
    assert response.headers["X-Request-Id"] == "abc-123_DEF-456"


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
    assert response.headers["X-Request-Id"] == "trace-me-0001"
    assert response.json()["error"]["request_id"] == "trace-me-0001"
