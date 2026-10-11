"""Settings and the D-P1-7 missing-credentials policy.

Local environments (``development``, ``test``) generate ephemeral secrets and log a
WARNING. Every other environment refuses to start on unsafe configuration; messages
name the variable, never its value.
"""

from __future__ import annotations

import logging
import os
import secrets
from typing import Literal
from urllib.parse import parse_qs, unquote, urlsplit

from pydantic import SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.platform.logging import log_event

logger = logging.getLogger("app.platform.settings")

AppEnv = Literal["development", "test", "staging", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]
LOCAL_ENVS: frozenset[str] = frozenset({"development", "test"})

# Admin TOTP (EP-AUTH-12) does not exist yet (D8). Flip only when it is implemented
# and enrolled; until then ADMIN_API_ENABLED=true is refused outside local envs.
ADMIN_TOTP_IMPLEMENTED = False

MIN_SECRET_LENGTH = 32
MIN_SECRET_DISTINCT_CHARS = 16
# Refused anywhere in a secret, case-insensitively: real secrets are random, not words.
_PLACEHOLDER_WORDS = (
    "change-me",
    "change_me",
    "changeme",
    "replace-me",
    "replaceme",
    "placeholder",
    "example",
    "secret",
    "password",
    "dev-only",
    "dev_only",
    "test",
)
# Credential that must live only in the release/migrate step (SEC-SEC-06).
# Also refused (every environment): the migrator's and the superuser's passwords (Compose
# `.env` names) and PGSERVICE (a libpq service file can carry another user and password)
# (RG1 review L3).
MIGRATOR_ENV_VARS = (
    "MIGRATOR_DATABASE_URL",
    "APP_MIGRATOR_DB_PASSWORD",
    "POSTGRES_PASSWORD",
    "PGSERVICE",
)
# Roles that must never be the runtime DATABASE_URL user, in any environment: the migrator
# owns every object (DATABASE_SCHEMA 2.1) and postgres is the superuser (P1-T02 review F3).
PRIVILEGED_DB_ROLES: frozenset[str] = frozenset({"app_migrator", "postgres"})


class SettingsError(RuntimeError):
    """Configuration is unsafe or invalid. Lists variable names only."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False, frozen=True)

    # Required, no default: a missing APP_ENV must never fail open into local behaviour.
    app_env: AppEnv
    debug: bool = False
    log_level: LogLevel = "INFO"

    csrf_hmac_secret: SecretStr = SecretStr("")
    limiter_pepper: SecretStr = SecretStr("")

    registration_mode: Literal["closed", "invite_only", "open"] = "invite_only"
    priv4_release_condition_passed: bool = False

    email_adapter: Literal["outbox", "smtp"] = "outbox"
    smtp_host: str | None = None
    smtp_port: int = 1025
    smtp_from: str | None = None

    admin_api_enabled: bool = False

    # Runtime role connection (app_api for the API, app_worker for the worker). Optional until
    # P1-T03 wires the engine; never the migrator or superuser role.
    database_url: SecretStr | None = None

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @property
    def is_local(self) -> bool:
        return self.app_env in LOCAL_ENVS

    @property
    def email_configured(self) -> bool:
        """Capability flag: real SMTP delivery is configured (optional integration)."""
        return self.email_adapter == "smtp" and bool(self.smtp_host and self.smtp_from)


def _is_weak_secret(value: str) -> bool:
    lowered = value.lower()
    return (
        value != value.strip()
        or len(value) < MIN_SECRET_LENGTH
        or len(set(value)) < MIN_SECRET_DISTINCT_CHARS
        or any(word in lowered for word in _PLACEHOLDER_WORDS)
    )


def _migrator_vars_present() -> list[str]:
    """Privileged DB variables in the runtime env, matched case-insensitively (SEC-SEC-06)."""
    present = {key.upper() for key, value in os.environ.items() if value}
    return [name for name in MIGRATOR_ENV_VARS if name in present]


def _pguser_values() -> set[str]:
    """PGUSER values in the environment (name matched case-insensitively, value normalized)."""
    return {
        value.strip().lower()
        for key, value in os.environ.items()
        if key.upper() == "PGUSER" and value.strip()
    }


def _database_url_users(url: str) -> set[str]:
    """Every user name a libpq-style URL can carry: the userinfo part and ?user=."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return set()
    users: set[str] = set()
    if parts.username:
        users.add(unquote(parts.username))
    for value in parse_qs(parts.query).get("user", []):
        users.add(value)
    return {user.strip().lower() for user in users}


def _env_names(error: ValidationError) -> list[str]:
    names: list[str] = []
    for item in error.errors(include_input=False, include_url=False):
        loc = item["loc"]
        names.append(str(loc[0]).upper() if loc else "SETTINGS")
    return sorted(set(names))


def load_settings() -> Settings:
    """Read the environment, apply D-P1-7, or raise SettingsError naming variables."""
    try:
        raw = Settings()
    except ValidationError as exc:
        raise SettingsError(
            "Refusing to start: missing or invalid value for " + ", ".join(_env_names(exc))
        ) from None

    problems: list[str] = []
    updates: dict[str, SecretStr] = {}

    # Every environment, local included: a runtime process must never connect as the
    # migrator or superuser role (the message names the variable only, never the URL).
    if raw.database_url is not None and (
        _database_url_users(raw.database_url.get_secret_value()) & PRIVILEGED_DB_ROLES
    ):
        problems.append(
            "DATABASE_URL must use the app_api or app_worker role, "
            "never app_migrator or postgres (use MIGRATOR_DATABASE_URL for migrations)"
        )
    # libpq falls back to PGUSER when the URL names no user, so a privileged PGUSER is refused
    # too (whether or not DATABASE_URL is set: any later libpq connection would inherit it).
    if _pguser_values() & PRIVILEGED_DB_ROLES:
        problems.append("PGUSER must not be app_migrator or postgres in the API/worker environment")
    # The migrator credential belongs only to the release/migrate step (SEC-SEC-06), in every
    # environment: a host-run api must not share a shell that exported it.
    for name in _migrator_vars_present():
        problems.append(f"{name} must not be present in the API/worker environment")

    if raw.is_local:
        for field in ("csrf_hmac_secret", "limiter_pepper"):
            value = getattr(raw, field).get_secret_value()
            if _is_weak_secret(value):
                updates[field] = SecretStr(secrets.token_urlsafe(48))
                log_event(logger, logging.WARNING, f"settings.ephemeral_secret:{field}")
    else:
        for field in ("csrf_hmac_secret", "limiter_pepper"):
            value = getattr(raw, field).get_secret_value()
            if not value:
                problems.append(f"{field.upper()} is missing")
            elif _is_weak_secret(value):
                problems.append(
                    f"{field.upper()} is weak (placeholder word, whitespace, too short "
                    "or too few distinct characters)"
                )
        csrf = raw.csrf_hmac_secret.get_secret_value()
        if csrf and csrf == raw.limiter_pepper.get_secret_value():
            problems.append("CSRF_HMAC_SECRET and LIMITER_PEPPER must be different values")
        if raw.debug:
            problems.append("DEBUG must not be enabled")
        if raw.registration_mode == "open" and not raw.priv4_release_condition_passed:
            problems.append(
                "REGISTRATION_MODE=open is refused until the NFR-PRIV-4 condition is recorded"
            )
        if raw.email_adapter == "outbox":
            problems.append("EMAIL_ADAPTER=outbox is DEV-ONLY")
        if raw.email_adapter == "smtp" and not raw.email_configured:
            problems.append("SMTP_HOST and SMTP_FROM are required when EMAIL_ADAPTER=smtp")
        if raw.admin_api_enabled and not ADMIN_TOTP_IMPLEMENTED:
            problems.append("ADMIN_API_ENABLED=true is refused until admin TOTP exists")

    if problems:
        raise SettingsError(f"Refusing to start (APP_ENV={raw.app_env}): " + "; ".join(problems))

    return raw.model_copy(update=updates) if updates else raw
