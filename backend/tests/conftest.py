"""Shared fixtures. Settings tests drive the real environment via monkeypatch."""

from __future__ import annotations

import os
import secrets
from collections.abc import Callable, Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

SETTING_ENV_NAMES = (
    "APP_ENV",
    "DEBUG",
    "LOG_LEVEL",
    "CSRF_HMAC_SECRET",
    "LIMITER_PEPPER",
    "REGISTRATION_MODE",
    "PRIV4_RELEASE_CONDITION_PASSED",
    "EMAIL_ADAPTER",
    "SMTP_HOST",
    "SMTP_PORT",
    "SMTP_FROM",
    "ADMIN_API_ENABLED",
    "MIGRATOR_DATABASE_URL",
    "DATABASE_URL",
)

DEPLOYED_ENVS = ("staging", "production")

# Words the weak-secret check refuses anywhere in a value; random test secrets avoid them.
_AVOID = ("change", "placeholder", "example", "secret", "password", "dev-only", "test")


def strong_secret() -> str:
    """A real random secret, as an operator would generate it (token_urlsafe(48))."""
    while True:
        value = secrets.token_urlsafe(48)
        if not any(word in value.lower() for word in _AVOID):
            return value


STRONG_SECRET = strong_secret()
STRONG_PEPPER = strong_secret()


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    wanted = set(SETTING_ENV_NAMES)
    for name in list(os.environ):
        if name.upper() in wanted:
            monkeypatch.delenv(name, raising=False)
    # APP_ENV is required (no default); tests run as "test" unless they override it.
    monkeypatch.setenv("APP_ENV", "test")


@pytest.fixture
def set_env(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    def _set(**values: str) -> None:
        for key, value in values.items():
            monkeypatch.setenv(key, value)

    return _set


@pytest.fixture(params=DEPLOYED_ENVS)
def deployed_env_name(request: pytest.FixtureRequest) -> str:
    """Every refusal test runs against both staging and production."""
    return str(request.param)


def _valid_deployed(app_env: str) -> dict[str, str]:
    return {
        "APP_ENV": app_env,
        "CSRF_HMAC_SECRET": STRONG_SECRET,
        "LIMITER_PEPPER": STRONG_PEPPER,
        "EMAIL_ADAPTER": "smtp",
        "SMTP_HOST": "smtp.mail.internal",
        "SMTP_FROM": "noreply@opportunity.internal",
    }


@pytest.fixture
def deployed_env(set_env: Callable[..., None], deployed_env_name: str) -> Callable[..., None]:
    """A valid staging/production environment; tests then break one thing at a time."""

    def _apply(**overrides: str) -> None:
        base = _valid_deployed(deployed_env_name)
        base.update(overrides)
        set_env(**base)

    return _apply


@pytest.fixture
def staging_env(set_env: Callable[..., None]) -> Callable[..., None]:
    def _apply(**overrides: str) -> None:
        base = _valid_deployed("staging")
        base.update(overrides)
        set_env(**base)

    return _apply


@pytest.fixture
def app() -> FastAPI:
    from app.main import create_app

    return create_app()


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
