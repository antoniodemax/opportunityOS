from __future__ import annotations

from fastapi.testclient import TestClient


def test_healthz_constant_body(client: TestClient) -> None:
    first = client.get("/healthz")
    second = client.get("/healthz")
    assert first.status_code == 200
    assert first.json() == {"status": "ok"}
    assert first.content == second.content


def test_readyz_ok_only(client: TestClient) -> None:
    response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ops_routes_are_at_root_not_under_api(client: TestClient) -> None:
    assert client.get("/api/v1/healthz").status_code == 404
    assert client.get("/api/v1/readyz").status_code == 404
