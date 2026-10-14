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

    # "disabled" (RG5 follow-up): nothing is ever sent; allowed in development/test/staging,
    # refused in production; /meta/features.email is false (app.email.disabled).
    email_adapter: Literal["outbox", "smtp", "disabled"] = "outbox"
    smtp_host: str | None = None
    smtp_port: int = 1025
    smtp_from: str | None = None
    # RG2 M6: transport security for SMTP. "none" (plain) is allowed only in development/test
    # (Mailpit); staging/production need "starttls" or "implicit" (both verify certificates).
    smtp_tls: Literal["none", "starttls", "implicit"] = "none"
    # Worker-only SMTP credentials (the API never sends mail and refuses SMTP_PASSWORD).
    smtp_username: str | None = None
    smtp_password: SecretStr = SecretStr("")

    admin_api_enabled: bool = False

    # P1-T09/T10 identity. K_GATE_CURRENT ("<key_id>:<64 hex>") is API-only (DATABASE_SCHEMA
    # 2.5); the sealing private key is worker-only and the public key API-only (6.1, N-1).
    k_gate_current: SecretStr = SecretStr("")
    email_seal_public_key: str = ""
    email_seal_private_key: SecretStr = SecretStr("")
    # SPA origin(s) allowed on unsafe requests (CSRF origin check, NFR-SEC-4); comma-separated.
    allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    # Base URL of the SPA used in emailed links (the token travels in the URL fragment).
    public_app_url: str = "http://localhost:5173"
    # Global Argon2 semaphore (SEC-AUTH-09): 2-4 concurrent hashes.
    password_hash_concurrency: int = 3
    # Shared secret the edge rewrite adds as X-Edge-Auth; unset = per-IP limits OFF (D9).
    trusted_proxy_secret: SecretStr = SecretStr("")

    # P1-T21: append-only deletion ledger OUTSIDE the database (DATABASE_SCHEMA 6.3). Worker
    # only. Empty: a local default in development/test; staging/production refuse to start
    # the worker without an absolute path (storage not restored with the database).
    deletion_ledger_path: str = ""

    # Opt-in (default off): /readyz reports ready when the database is AHEAD of this image (a
    # revision the image does not know, i.e. after rolling the image back across a migration),
    # with a WARNING readyz.db_ahead. Empty or known-older databases are never ready.
    readyz_allow_db_ahead: bool = False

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
    def origins(self) -> frozenset[str]:
        return frozenset(
            o.strip().rstrip("/") for o in self.allowed_origins.split(",") if o.strip()
        )

    @property
    def ip_limits_enabled(self) -> bool:
        return bool(self.trusted_proxy_secret.get_secret_value())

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


Role = Literal["api", "worker"]

# Variables only the API may hold; the worker refuses to start with any of them (2.5: the worker
# never holds K_gate). Matched case-insensitively, any K_GATE* name.
_GATE_PREFIX = "K_GATE"


def _gate_vars_present() -> list[str]:
    return sorted(
        {k.upper() for k, v in os.environ.items() if v and k.upper().startswith(_GATE_PREFIX)}
    )


def _api_forbidden_vars() -> list[str]:
    """Worker-only secrets the API refuses, matched case-insensitively (RG2 L5, M6)."""
    return sorted(
        {
            k.upper()
            for k, v in os.environ.items()
            if v and (k.upper().startswith("EMAIL_SEAL_PRIVATE") or k.upper() == "SMTP_PASSWORD")
        }
    )


def _identity_checks(raw: Settings, role: Role, problems: list[str]) -> dict[str, object]:
    """Role-specific key rules (P1-T09 item 5 and 8, P1-T10 item 0). Returns local updates."""
    from app.email import seal
    from app.platform import ctxproof  # local import: ctxproof imports nothing from here

    updates: dict[str, object] = {}
    if role == "api":
        for name in _api_forbidden_vars():
            problems.append(f"{name} must not be present in the API environment")
        gate = raw.k_gate_current.get_secret_value()
        if gate:
            try:
                ctxproof.parse_key(gate)
            except ValueError:
                problems.append("K_GATE_CURRENT is invalid (expected <key_id>:<64 hex chars>)")
        elif raw.is_local:
            updates["k_gate_current"] = SecretStr(ctxproof.ephemeral_key())
            log_event(logger, logging.WARNING, "settings.ephemeral_secret:k_gate_current")
        else:
            problems.append("K_GATE_CURRENT is missing")
        pub = raw.email_seal_public_key
        if pub:
            try:
                seal.parse_public_key(pub)
            except ValueError:
                problems.append("EMAIL_SEAL_PUBLIC_KEY is invalid")
        elif raw.is_local:
            updates["email_seal_public_key"] = seal.generate_keypair()[0]
            log_event(logger, logging.WARNING, "settings.ephemeral_secret:email_seal_public_key")
        else:
            problems.append("EMAIL_SEAL_PUBLIC_KEY is missing")
    else:
        for name in _gate_vars_present():
            problems.append(f"{name} must not be present in the worker environment")
        priv = raw.email_seal_private_key.get_secret_value()
        if priv:
            try:
                seal.parse_private_key(priv)
            except ValueError:
                problems.append("EMAIL_SEAL_PRIVATE_KEY is invalid")
        elif raw.is_local:
            updates["email_seal_private_key"] = SecretStr(seal.generate_keypair()[1])
            log_event(logger, logging.WARNING, "settings.ephemeral_secret:email_seal_private_key")
        else:
            problems.append("EMAIL_SEAL_PRIVATE_KEY is missing")
    if not 2 <= raw.password_hash_concurrency <= 4:
        problems.append("PASSWORD_HASH_CONCURRENCY must be between 2 and 4")
    return updates


def load_settings(role: Role = "api") -> Settings:
    """Read the environment, apply D-P1-7, or raise SettingsError naming variables.

    ``role="worker"`` (P1-T09 item 8): the API-only secrets (CSRF_HMAC_SECRET, LIMITER_PEPPER)
    are not required, any K_GATE* variable is refused and EMAIL_SEAL_PRIVATE_KEY is required;
    the API refuses EMAIL_SEAL_PRIVATE_KEY and requires K_GATE_CURRENT and
    EMAIL_SEAL_PUBLIC_KEY (outside development/test, where ephemeral values are generated).
    """
    try:
        raw = Settings()
    except ValidationError as exc:
        raise SettingsError(
            "Refusing to start: missing or invalid value for " + ", ".join(_env_names(exc))
        ) from None

    problems: list[str] = []
    updates: dict[str, object] = {}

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

    updates.update(_identity_checks(raw, role, problems))

    if raw.is_local:
        for field in ("csrf_hmac_secret", "limiter_pepper") if role == "api" else ():
            value = getattr(raw, field).get_secret_value()
            if _is_weak_secret(value):
                updates[field] = SecretStr(secrets.token_urlsafe(48))
                log_event(logger, logging.WARNING, f"settings.ephemeral_secret:{field}")
    else:
        for field in ("csrf_hmac_secret", "limiter_pepper") if role == "api" else ():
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
        if raw.email_adapter == "disabled" and raw.app_env == "production":
            problems.append("EMAIL_ADAPTER=disabled is refused in production (mail must be sent)")
        if raw.email_adapter == "smtp" and not raw.email_configured:
            problems.append("SMTP_HOST and SMTP_FROM are required when EMAIL_ADAPTER=smtp")
        if raw.email_adapter == "smtp" and raw.smtp_tls == "none":
            problems.append("SMTP_TLS must be starttls or implicit (plain SMTP is DEV-ONLY)")
        if (
            role == "worker"
            and raw.email_adapter == "smtp"
            and not (raw.smtp_username and raw.smtp_password.get_secret_value())
        ):
            problems.append("SMTP_USERNAME and SMTP_PASSWORD are required for the worker")
        # T21 review L-3: no deployed worker without the deletion ledger outside the database.
        if role == "worker" and not (
            raw.deletion_ledger_path and raw.deletion_ledger_path.startswith("/")
        ):
            problems.append("DELETION_LEDGER_PATH must be an absolute path for the worker")
        # RG2 L3: browser-facing origins and emailed links are https outside local envs.
        if any(not o.startswith("https://") for o in raw.origins) or not raw.origins:
            problems.append("ALLOWED_ORIGINS must list https origins only")
        if not raw.public_app_url.startswith("https://"):
            problems.append("PUBLIC_APP_URL must be an https URL")
        if role == "api" and not raw.ip_limits_enabled:
            # RG2 M3: not fatal (documented degradation), but never silent.
            log_event(logger, logging.WARNING, "settings.ip_limits_off:trusted_proxy_secret_unset")
        if raw.admin_api_enabled and not ADMIN_TOTP_IMPLEMENTED:
            problems.append("ADMIN_API_ENABLED=true is refused until admin TOTP exists")

    if problems:
        raise SettingsError(f"Refusing to start (APP_ENV={raw.app_env}): " + "; ".join(problems))

    return raw.model_copy(update=updates) if updates else raw
