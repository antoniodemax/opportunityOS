# Backend (FastAPI)

Python 3.12, managed by [uv](https://docs.astral.sh/uv/). Layout follows `docs/ARCHITECTURE.md` section 4 and ADR 0009.

## Setup and checks

```bash
cd backend
uv sync --frozen
uv run ruff check . && uv run ruff format --check .
uv run mypy app
uv run pytest -q --cov=app --cov-fail-under=80
```

## Run locally

```bash
cp ../.env.example ../.env      # sets APP_ENV=development; no real secrets needed locally
uv run --env-file ../.env uvicorn app.main:create_app --factory --port 8000
# or, without a .env file:
APP_ENV=development uv run uvicorn app.main:create_app --factory --port 8000
curl -fsS localhost:8000/healthz
curl -fsS localhost:8000/api/v1/meta/features
```

`APP_ENV` is required and has no default: startup refuses with a `SettingsError` naming `APP_ENV`
when it is unset or not one of `development | test | staging | production`. The test suite sets
`APP_ENV=test` itself (`tests/conftest.py`). From P1-T02, Docker Compose consumes `.env` instead.

## Configuration policy (D-P1-7)

Settings are read from environment variables (`.env.example` lists all of them).
In `APP_ENV=development`/`test` missing or weak secrets are replaced by ephemeral ones with a WARNING.
In any other environment startup is refused, naming the variable (never its value), for:

- missing or weak `CSRF_HMAC_SECRET` / `LIMITER_PEPPER` (weak = leading/trailing whitespace, fewer
  than 32 characters, fewer than 16 distinct characters, or a placeholder word anywhere, case-insensitive:
  `change-me`, `placeholder`, `example`, `secret`, `password`, `dev-only`, `test`, ...);
- `CSRF_HMAC_SECRET` equal to `LIMITER_PEPPER`;
- `DEBUG=true`; `REGISTRATION_MODE=open` without `PRIV4_RELEASE_CONDITION_PASSED=true`;
- the DEV-ONLY `outbox` email adapter, or `EMAIL_ADAPTER=smtp` without `SMTP_HOST` and `SMTP_FROM`;
- `ADMIN_API_ENABLED=true` (no admin TOTP yet);
- `MIGRATOR_DATABASE_URL` present in the runtime environment (any letter case).

Invalid enum values (`APP_ENV`, `LOG_LEVEL` = `DEBUG|INFO|WARNING|ERROR`, `REGISTRATION_MODE`,
`EMAIL_ADAPTER`) are refused in every environment. Generate secrets with
`python -c "import secrets; print(secrets.token_urlsafe(48))"` (one per variable).

## Logging

Structured JSON, allow-listed fields only (`app/platform/logging.py`): request id, route template,
status, duration, user-agent family, coarse error code and exception class. Anything else is dropped.

## Ops endpoints

`GET /healthz` (liveness), `GET /readyz` (readiness; DB and migration checks arrive in P1-T03),
`GET /api/v1/meta/features` (public capability flags; `email` is true only with
`EMAIL_ADAPTER=smtp` plus `SMTP_HOST` and `SMTP_FROM`; `ip_limits` is omitted in production).
`/docs`, `/redoc` and `/openapi.json` are served only in `development`/`test`.

HTTP errors keep their 4xx status and stable code (unmapped 4xx use `BAD_REQUEST` with the original
status; 5xx other than 503 become `INTERNAL_ERROR`/500) and keep `Allow`, `Retry-After` and
`WWW-Authenticate` headers.
