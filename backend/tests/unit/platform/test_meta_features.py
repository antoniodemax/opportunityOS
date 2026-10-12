from __future__ import annotations

from collections.abc import Callable

import pytest
from app.main import create_app
from fastapi.testclient import TestClient

Env = Callable[..., None]


def _features() -> dict[str, object]:
    with TestClient(create_app()) as c:
        response = c.get("/api/v1/meta/features")
    assert response.status_code == 200
    body: dict[str, object] = response.json()
    return body


def test_features_shape_and_no_auth(client: TestClient) -> None:
    response = client.get("/api/v1/meta/features")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    body = response.json()
    assert set(body) == {
        "registration_mode",
        "email",
        "admin_api",
        "ip_limits",
        "ai",
        "sources",
        "policy_versions",
    }
    # RG2 L4: the mode comes from system_settings; with no database it is reported closed.
    assert body["registration_mode"] == "closed"
    # Constant shape without a database: no enabled sources known, versions unknown (null).
    assert body["sources"] == []
    assert body["policy_versions"] is None
    assert body["email"] is False
    assert body["ai"] is False
    for key in ("email", "admin_api", "ip_limits", "ai"):
        assert isinstance(body[key], bool)


def test_features_expose_no_secret_values(set_env: Env) -> None:
    set_env(
        CSRF_HMAC_SECRET="z" * 40,
        EMAIL_ADAPTER="smtp",
        SMTP_HOST="mailpit",
        SMTP_FROM="a@b.internal",
    )
    with TestClient(create_app()) as c:
        response = c.get("/api/v1/meta/features")
    assert "z" * 40 not in response.text
    assert "mailpit" not in response.text
    assert response.json()["email"] is True


def test_features_email_true_only_with_smtp_adapter_host_and_from(set_env: Env) -> None:
    set_env(EMAIL_ADAPTER="smtp", SMTP_HOST="mailpit", SMTP_FROM="a@b.internal")
    assert _features()["email"] is True


def test_features_email_false_with_outbox_adapter_even_if_smtp_set(set_env: Env) -> None:
    set_env(EMAIL_ADAPTER="outbox", SMTP_HOST="mailpit", SMTP_FROM="a@b.internal")
    assert _features()["email"] is False


def test_features_registration_mode_ignores_the_env_setting(set_env: Env) -> None:
    set_env(REGISTRATION_MODE="invite_only")
    assert _features()["registration_mode"] == "closed"  # no database row readable


def test_features_ip_limits_present_in_staging(staging_env: Env) -> None:
    staging_env()
    assert _features()["ip_limits"] is False


def test_features_ip_limits_omitted_in_production(staging_env: Env) -> None:
    staging_env(APP_ENV="production")
    body = _features()
    assert "ip_limits" not in body
    assert body["email"] is True


@pytest.mark.parametrize("path", ["/docs", "/openapi.json", "/redoc"])
def test_api_docs_hidden_in_deployed_envs(deployed_env: Env, path: str) -> None:
    deployed_env()
    with TestClient(create_app()) as c:
        response = c.get(path)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


@pytest.mark.parametrize("path", ["/docs", "/openapi.json", "/redoc"])
def test_api_docs_served_in_development(set_env: Env, path: str) -> None:
    set_env(APP_ENV="development")
    with TestClient(create_app()) as c:
        assert c.get(path).status_code == 200
