from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


def test_healthz_constant_body(client: TestClient) -> None:
    first = client.get("/healthz")
    second = client.get("/healthz")
    assert first.status_code == 200
    assert first.json() == {"status": "ok"}
    assert first.content == second.content


def test_readyz_not_ready_without_database_url(client: TestClient) -> None:
    # P1-T03: readiness needs a reachable database at the migration head; with no
    # DATABASE_URL the process cannot serve, so it reports not_ready (503), body only.
    response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}


def test_readyz_unreachable_database_is_not_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.main import create_app

    # Port 9 (discard) on loopback: nothing listens, so the connect fails fast.
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://app_api:pw@127.0.0.1:9/none")
    with TestClient(create_app(), raise_server_exceptions=False) as test_client:
        response = test_client.get("/readyz")
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}
    assert b"127.0.0.1" not in response.content


def test_ops_routes_are_at_root_not_under_api(client: TestClient) -> None:
    assert client.get("/api/v1/healthz").status_code == 404
    assert client.get("/api/v1/readyz").status_code == 404
