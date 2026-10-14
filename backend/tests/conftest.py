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
    "PGUSER",
    # P1-T09/T10 identity settings
    "K_GATE_CURRENT",
    "K_GATE_PREVIOUS",
    "EMAIL_SEAL_PUBLIC_KEY",
    "EMAIL_SEAL_PRIVATE_KEY",
    "ALLOWED_ORIGINS",
    "PUBLIC_APP_URL",
    "PASSWORD_HASH_CONCURRENCY",
    "TRUSTED_PROXY_SECRET",
    "SMTP_TLS",
    "SMTP_USERNAME",
    "SMTP_PASSWORD",
    "READYZ_ALLOW_DB_AHEAD",
    "DELETION_LEDGER_PATH",
    # Present in ../.env for Compose and the DB harness; refused by Settings in the runtime
    # environment, so they are removed before every create_app() (RG1 review L3).
    "APP_MIGRATOR_DB_PASSWORD",
    "POSTGRES_PASSWORD",
    "PGSERVICE",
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


_GATE_SPEC = "1:" + secrets.token_hex(32)


def _seal_pub() -> str:
    from app.email.seal import generate_keypair

    return generate_keypair()[0]


_SEAL_PUB = _seal_pub()


def _valid_deployed(app_env: str) -> dict[str, str]:
    return {
        "APP_ENV": app_env,
        "K_GATE_CURRENT": _GATE_SPEC,
        "EMAIL_SEAL_PUBLIC_KEY": _SEAL_PUB,
        "CSRF_HMAC_SECRET": STRONG_SECRET,
        "LIMITER_PEPPER": STRONG_PEPPER,
        "EMAIL_ADAPTER": "smtp",
        "SMTP_HOST": "smtp.mail.internal",
        "SMTP_FROM": "noreply@opportunity.internal",
        "SMTP_TLS": "starttls",
        "ALLOWED_ORIGINS": "https://app.opportunity.internal",
        "PUBLIC_APP_URL": "https://app.opportunity.internal",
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


# --- Database fixtures (P1-T03; TEST_STRATEGY 4.2) --------------------------------------------
# Tests that need Postgres use the `db_cluster` / `scratch_db` / `migrated_db` fixtures. The
# harness connects as the superuser ONLY to create and drop scratch databases and to apply the
# bootstrap (infra/postgres/grants.sql); every assertion about privileges runs as app_api,
# app_worker or app_migrator. Inputs (never hard-coded):
#   TEST_ADMIN_URL            superuser URL, e.g. postgresql+psycopg://postgres:...@127.0.0.1:55432/postgres
#   APP_MIGRATOR_DB_PASSWORD, APP_API_DB_PASSWORD, APP_WORKER_DB_PASSWORD   (same names as .env)
# Without them the DB tests are SKIPPED with a "BLOCKED:" reason (visible in -ra); with
# REQUIRE_DB_TESTS=1 (CI) they FAIL instead, so a missing database can never pass silently.

import dataclasses  # noqa: E402
import uuid as _uuid  # noqa: E402
from pathlib import Path  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
GRANTS_SQL = REPO_ROOT / "infra" / "postgres" / "grants.sql"
DB_ROLE_PASSWORD_ENV = {
    "app_migrator": "APP_MIGRATOR_DB_PASSWORD",
    "app_api": "APP_API_DB_PASSWORD",
    "app_worker": "APP_WORKER_DB_PASSWORD",
}


@dataclasses.dataclass(frozen=True)
class DbCluster:
    admin_url: str
    passwords: dict[str, str]

    def url(self, role: str, database: str) -> str:
        from sqlalchemy.engine import make_url

        if role == "postgres":
            return make_url(self.admin_url).set(database=database).render_as_string(False)
        return (
            make_url(self.admin_url)
            .set(username=role, password=self.passwords[role], database=database)
            .render_as_string(False)
        )

    def admin_exec(self, *statements: str, database: str = "postgres") -> None:
        from sqlalchemy import create_engine, pool

        engine = create_engine(
            self.url("postgres", database), poolclass=pool.NullPool, isolation_level="AUTOCOMMIT"
        )
        try:
            with engine.connect() as conn:
                raw = conn.connection.driver_connection  # psycopg: no params, no % parsing
                assert raw is not None
                for statement in statements:
                    raw.execute(statement)
        finally:
            engine.dispose()


def _db_blocked(reason: str) -> None:
    if os.environ.get("REQUIRE_DB_TESTS") == "1":
        pytest.fail(f"BLOCKED (REQUIRE_DB_TESTS=1): {reason}")
    pytest.skip(f"BLOCKED: {reason}")


@pytest.fixture(scope="session")
def db_cluster() -> DbCluster:
    admin_url = os.environ.get("TEST_ADMIN_URL", "")
    missing = [name for name in DB_ROLE_PASSWORD_ENV.values() if not os.environ.get(name)]
    if not admin_url or missing:
        _db_blocked(
            "set TEST_ADMIN_URL and "
            + ", ".join(DB_ROLE_PASSWORD_ENV.values())
            + " (docker compose up -d --wait db; see backend/README.md)"
        )
    cluster = DbCluster(
        admin_url=admin_url,
        passwords={role: os.environ[env] for role, env in DB_ROLE_PASSWORD_ENV.items()},
    )
    try:
        cluster.admin_exec("SELECT 1")
    except Exception as exc:  # pragma: no cover - environment dependent
        _db_blocked(f"cannot connect with TEST_ADMIN_URL ({type(exc).__name__})")
    return cluster


def create_scratch_database(cluster: DbCluster) -> str:
    """Empty database owned by app_migrator with the bootstrap grants applied."""
    name = f"oos_t_{_uuid.uuid4().hex[:12]}"
    cluster.admin_exec(f'CREATE DATABASE "{name}" OWNER app_migrator')
    try:
        cluster.admin_exec(GRANTS_SQL.read_text(encoding="utf-8"), database=name)
    except BaseException:
        drop_scratch_database(cluster, name)
        raise
    return name


def drop_scratch_database(cluster: DbCluster, name: str) -> None:
    cluster.admin_exec(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def scratch_db(db_cluster: DbCluster) -> Iterator[str]:
    name = create_scratch_database(db_cluster)
    try:
        yield name
    finally:
        drop_scratch_database(db_cluster, name)


def alembic_cfg(cluster: DbCluster, database: str) -> object:
    from app.platform.migrate import alembic_config

    cfg = alembic_config()
    cfg.attributes["migrator_url"] = cluster.url("app_migrator", database)
    cfg.attributes["skip_logging_config"] = True
    return cfg


@pytest.fixture
def migrated_db(db_cluster: DbCluster, scratch_db: str) -> str:
    from alembic import command

    command.upgrade(alembic_cfg(db_cluster, scratch_db), "head")  # type: ignore[arg-type]
    return scratch_db
