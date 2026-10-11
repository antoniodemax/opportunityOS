"""D-P1-7 missing-credentials policy (P1-T01 acceptance 3).

Every refusal test runs against both staging and production (``deployed_env``).
"""

from __future__ import annotations

import logging
from collections.abc import Callable

import pytest
from app.platform.settings import Settings, SettingsError, load_settings

from tests.conftest import STRONG_PEPPER, STRONG_SECRET, strong_secret

Env = Callable[..., None]


def _refused() -> str:
    with pytest.raises(SettingsError) as exc:
        load_settings()
    return str(exc.value)


# --- APP_ENV is required -------------------------------------------------------------------


def test_missing_app_env_refuses_and_names_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APP_ENV", raising=False)
    message = _refused()
    assert "APP_ENV" in message


def test_empty_app_env_refuses(set_env: Env) -> None:
    set_env(APP_ENV="")
    assert "APP_ENV" in _refused()


def test_unknown_app_env_refuses_without_echoing_value(set_env: Env) -> None:
    set_env(APP_ENV="prod-ish-marker")
    message = _refused()
    assert "APP_ENV" in message
    assert "prod-ish-marker" not in message


# --- Local environments ----------------------------------------------------------------------


@pytest.mark.parametrize("app_env", ["development", "test"])
def test_local_with_no_secrets_boots_with_ephemeral_secret_and_warns(
    set_env: Env, caplog: pytest.LogCaptureFixture, app_env: str
) -> None:
    set_env(APP_ENV=app_env)
    with caplog.at_level(logging.WARNING):
        settings = load_settings()
    assert settings.app_env == app_env
    assert len(settings.csrf_hmac_secret.get_secret_value()) >= 32
    assert len(settings.limiter_pepper.get_secret_value()) >= 32
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert any("csrf_hmac_secret" in str(getattr(r, "event", "")) for r in warnings)
    secret = settings.csrf_hmac_secret.get_secret_value()
    assert all(secret not in r.getMessage() for r in caplog.records)


def test_development_ephemeral_secrets_differ_per_load() -> None:
    first = load_settings().csrf_hmac_secret.get_secret_value()
    second = load_settings().csrf_hmac_secret.get_secret_value()
    assert first != second


def test_development_may_enable_admin_api_and_outbox(set_env: Env) -> None:
    set_env(APP_ENV="development", ADMIN_API_ENABLED="true", EMAIL_ADAPTER="outbox")
    settings = load_settings()
    assert settings.admin_api_enabled is True
    assert settings.email_adapter == "outbox"


# --- Deployed environments: valid config boots ------------------------------------------------


def test_deployed_valid_configuration_boots(deployed_env: Env, deployed_env_name: str) -> None:
    deployed_env()
    settings = load_settings()
    assert settings.app_env == deployed_env_name
    assert settings.csrf_hmac_secret.get_secret_value() == STRONG_SECRET
    assert settings.limiter_pepper.get_secret_value() == STRONG_PEPPER


def test_deployed_open_registration_allowed_once_priv4_recorded(deployed_env: Env) -> None:
    deployed_env(REGISTRATION_MODE="open", PRIV4_RELEASE_CONDITION_PASSED="true")
    assert load_settings().registration_mode == "open"


# --- Deployed environments: refusals ----------------------------------------------------------


@pytest.mark.parametrize("name", ["CSRF_HMAC_SECRET", "LIMITER_PEPPER"])
def test_deployed_missing_secret_refuses_and_names_variable(
    set_env: Env, deployed_env_name: str, name: str
) -> None:
    present = {"CSRF_HMAC_SECRET": STRONG_SECRET, "LIMITER_PEPPER": STRONG_PEPPER}
    del present[name]
    set_env(APP_ENV=deployed_env_name, **present)
    assert name in _refused()


WEAK_SECRETS = {
    "short": "tiny-random-Qz8",
    "prefix-placeholder": "change-me-to-a-long-random-value-xxxxxxxx",
    "leading-space": " " + strong_secret(),
    "trailing-newline": strong_secret() + "\n",
    "low-entropy": "a" * 32,
    "low-entropy-long": "ab" * 40,
    "mid-word-placeholder": "Zq9" + "xY7kLm3Np" + "PLACEHOLDER" + "Wv2Rt5Hj8Gb4Fd6Sa1",
    "mid-word-secret": "Q1w2E3r4T5y6U7i8O9p0" + "Secret" + "AsDfGhJkLzXcVbNm",
    "mid-word-password": "Q1w2E3r4T5y6U7i8O9p0" + "pAsSwOrD" + "AsDfGhJkLzXcVbNm",
    "mid-word-example": "Q1w2E3r4T5y6U7i8O9p0" + "example" + "AsDfGhJkLzXcVbNm",
    "mid-word-dev-only": "Q1w2E3r4T5y6U7i8O9p0" + "DEV-ONLY" + "AsDfGhJkLzXcVbNm",
    "mid-word-test": "Q1w2E3r4T5y6U7i8O9p0" + "tEsT" + "AsDfGhJkLzXcVbNmZz",
    "mid-word-change-me": "Q1w2E3r4T5y6U7i8O9p0" + "Change-Me" + "AsDfGhJkLzXcVbNm",
}


@pytest.mark.parametrize("name", ["CSRF_HMAC_SECRET", "LIMITER_PEPPER"])
@pytest.mark.parametrize("value", list(WEAK_SECRETS.values()), ids=list(WEAK_SECRETS))
def test_deployed_weak_secret_refused_without_echoing_value(
    deployed_env: Env, name: str, value: str
) -> None:
    deployed_env(**{name: value})
    message = _refused()
    assert name in message
    assert value.strip() not in message


def test_deployed_identical_csrf_secret_and_pepper_refused(deployed_env: Env) -> None:
    deployed_env(LIMITER_PEPPER=STRONG_SECRET)
    message = _refused()
    assert "CSRF_HMAC_SECRET" in message
    assert "LIMITER_PEPPER" in message
    assert STRONG_SECRET not in message


def test_deployed_debug_true_refused(deployed_env: Env) -> None:
    deployed_env(DEBUG="true")
    assert "DEBUG" in _refused()


def test_deployed_open_registration_refused_until_priv4_recorded(deployed_env: Env) -> None:
    deployed_env(REGISTRATION_MODE="open")
    assert "REGISTRATION_MODE" in _refused()


def test_deployed_outbox_email_adapter_refused(deployed_env: Env) -> None:
    deployed_env(EMAIL_ADAPTER="outbox")
    assert "EMAIL_ADAPTER" in _refused()


@pytest.mark.parametrize("missing", ["SMTP_HOST", "SMTP_FROM"])
def test_deployed_smtp_adapter_without_host_or_from_refused(
    deployed_env: Env, missing: str
) -> None:
    deployed_env(**{missing: ""})
    assert missing in _refused()


def test_deployed_admin_api_without_totp_refused(deployed_env: Env) -> None:
    deployed_env(ADMIN_API_ENABLED="true")
    assert "ADMIN_API_ENABLED" in _refused()


@pytest.mark.parametrize(
    "var_name", ["MIGRATOR_DATABASE_URL", "migrator_database_url", "Migrator_Database_Url"]
)
def test_deployed_with_migrator_credential_in_runtime_env_refused(
    deployed_env: Env, set_env: Env, var_name: str
) -> None:
    deployed_env()
    set_env(**{var_name: "postgresql://app_migrator:hunter2@db/x"})
    message = _refused()
    assert "MIGRATOR_DATABASE_URL" in message
    assert "hunter2" not in message


def test_deployed_all_violations_reported_together(set_env: Env, deployed_env_name: str) -> None:
    set_env(APP_ENV=deployed_env_name, DEBUG="true", REGISTRATION_MODE="open")
    message = _refused()
    for name in ("CSRF_HMAC_SECRET", "LIMITER_PEPPER", "DEBUG", "REGISTRATION_MODE"):
        assert name in message


# --- Validation of individual values ---------------------------------------------------------


def test_invalid_enum_value_names_variable_not_value(set_env: Env) -> None:
    set_env(REGISTRATION_MODE="wide-open-lol")
    message = _refused()
    assert "REGISTRATION_MODE" in message
    assert "wide-open-lol" not in message


@pytest.mark.parametrize("value", ["VERBOSE", "TRACE", "critical-marker", ""])
def test_invalid_log_level_refused(set_env: Env, value: str) -> None:
    set_env(LOG_LEVEL=value)
    message = _refused()
    assert "LOG_LEVEL" in message
    if value:
        assert value not in message


@pytest.mark.parametrize("value", ["DEBUG", "INFO", "WARNING", "ERROR", "info"])
def test_valid_log_level_accepted(set_env: Env, value: str) -> None:
    set_env(LOG_LEVEL=value)
    assert load_settings().log_level == value.upper()


def test_settings_model_has_no_migrator_field() -> None:
    assert not [name for name in Settings.model_fields if "migrator" in name]


# --- DATABASE_URL must never carry the migrator or superuser role (P1-T02 review F3) --------

ALL_ENVS = ("development", "test", "staging", "production")


@pytest.mark.parametrize("app_env", ALL_ENVS)
@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://app_migrator:hunter2@db:5432/opportunity",
        "postgresql+psycopg://postgres:hunter2@127.0.0.1:55432/postgres",
        "postgresql://APP_MIGRATOR:hunter2@db/opportunity",
        "postgresql://app%5Fmigrator:hunter2@db/opportunity",
        "postgresql://app_api:hunter2@db/opportunity?user=postgres",
    ],
)
def test_database_url_with_privileged_role_refused_in_every_env(
    deployed_env: Env, set_env: Env, app_env: str, url: str
) -> None:
    deployed_env()
    set_env(APP_ENV=app_env, DATABASE_URL=url)
    message = _refused()
    assert "DATABASE_URL" in message
    assert "hunter2" not in message
    assert "@db" not in message


@pytest.mark.parametrize("app_env", ALL_ENVS)
@pytest.mark.parametrize("role", ["app_api", "app_worker"])
def test_database_url_with_app_role_accepted(
    deployed_env: Env, set_env: Env, app_env: str, role: str
) -> None:
    deployed_env()
    set_env(APP_ENV=app_env, DATABASE_URL=f"postgresql+psycopg://{role}:pw@db:5432/opportunity")
    settings = load_settings()
    assert settings.database_url is not None


def test_database_url_is_optional() -> None:
    assert load_settings().database_url is None


# --- Email capability flag (features.email) ---------------------------------------------------


def test_missing_smtp_gives_email_feature_false() -> None:
    assert load_settings().email_configured is False


def test_complete_smtp_gives_email_feature_true(set_env: Env) -> None:
    set_env(
        EMAIL_ADAPTER="smtp", SMTP_HOST="mailpit", SMTP_PORT="1025", SMTP_FROM="noreply@x.internal"
    )
    assert load_settings().email_configured is True


def test_smtp_host_with_outbox_adapter_gives_email_feature_false(set_env: Env) -> None:
    set_env(EMAIL_ADAPTER="outbox", SMTP_HOST="mailpit", SMTP_FROM="noreply@x.internal")
    assert load_settings().email_configured is False


@pytest.mark.parametrize("missing", ["SMTP_HOST", "SMTP_FROM"])
def test_smtp_adapter_without_host_or_from_gives_email_feature_false(
    set_env: Env, missing: str
) -> None:
    values = {"EMAIL_ADAPTER": "smtp", "SMTP_HOST": "mailpit", "SMTP_FROM": "noreply@x.internal"}
    del values[missing]
    set_env(**values)
    assert load_settings().email_configured is False


def test_secret_not_in_repr() -> None:
    settings = load_settings()
    assert settings.csrf_hmac_secret.get_secret_value() not in repr(settings)


# --- libpq PGUSER fallback and the migrator URL in the runtime env (T03 coordinator note) ----
# A DATABASE_URL without a user makes libpq use PGUSER; a privileged PGUSER must be refused the
# same way as a privileged user in the URL, in every environment.


@pytest.mark.parametrize("app_env", ALL_ENVS)
@pytest.mark.parametrize("pguser", ["postgres", "app_migrator", "APP_MIGRATOR", " postgres "])
def test_userless_database_url_with_privileged_pguser_refused(
    deployed_env: Env, set_env: Env, monkeypatch: pytest.MonkeyPatch, app_env: str, pguser: str
) -> None:
    deployed_env()
    set_env(APP_ENV=app_env, DATABASE_URL="postgresql+psycopg://db:5432/opportunity")
    monkeypatch.setenv("PGUSER", pguser)
    message = _refused()
    assert "PGUSER" in message
    assert "@db" not in message


@pytest.mark.parametrize("app_env", ALL_ENVS)
def test_privileged_pguser_refused_even_without_database_url(
    deployed_env: Env, set_env: Env, monkeypatch: pytest.MonkeyPatch, app_env: str
) -> None:
    deployed_env()
    set_env(APP_ENV=app_env)
    monkeypatch.setenv("PGUSER", "app_migrator")
    assert "PGUSER" in _refused()


@pytest.mark.parametrize("app_env", ALL_ENVS)
@pytest.mark.parametrize("pguser", ["app_api", "app_worker"])
def test_app_role_pguser_with_userless_url_accepted(
    deployed_env: Env, set_env: Env, monkeypatch: pytest.MonkeyPatch, app_env: str, pguser: str
) -> None:
    deployed_env()
    set_env(APP_ENV=app_env, DATABASE_URL="postgresql+psycopg://db:5432/opportunity")
    monkeypatch.setenv("PGUSER", pguser)
    assert load_settings().database_url is not None


@pytest.mark.parametrize("app_env", ["development", "test"])
@pytest.mark.parametrize("var_name", ["MIGRATOR_DATABASE_URL", "migrator_database_url"])
def test_migrator_url_in_runtime_env_refused_in_local_envs_too(
    set_env: Env, app_env: str, var_name: str
) -> None:
    set_env(APP_ENV=app_env, **{var_name: "postgresql://app_migrator:hunter2@db/x"})
    message = _refused()
    assert "MIGRATOR_DATABASE_URL" in message
    assert "hunter2" not in message


# --- Superuser/migrator secrets and libpq service files in the runtime env (RG1 review L3) ---


@pytest.mark.parametrize("app_env", ALL_ENVS)
@pytest.mark.parametrize(
    "var_name",
    ["APP_MIGRATOR_DB_PASSWORD", "POSTGRES_PASSWORD", "PGSERVICE", "postgres_password"],
)
def test_privileged_db_variables_refused_in_every_env(
    deployed_env: Env, set_env: Env, app_env: str, var_name: str
) -> None:
    deployed_env()
    set_env(APP_ENV=app_env, **{var_name: "hunter2-value"})
    message = _refused()
    assert var_name.upper() in message
    assert "hunter2" not in message
