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

## Docker Compose (P1-T02)

From the repo root (`compose.yaml`; image is `backend/Dockerfile`: uv 0.12.3, `python:3.12.13-slim-bookworm`,
deps from `uv.lock` via `uv sync --frozen --no-dev`, runs as non-root uid 10001):

```bash
cp -n .env.example .env          # local-only placeholder values
scripts/dev-up.sh                # = docker compose up -d --wait --build (proven form, see docs/PROGRESS.md)
curl -fsS localhost:8000/healthz # api; web on http://localhost:5173 (proxies /api), Mailpit UI on :8025
docker compose down              # add -v to also drop the local database volume
```

Services: `db` (`postgres:17.11-bookworm`, pinned by digest, `127.0.0.1:55432`, roles from
`infra/postgres/init-roles.sql`), `migrate` (one-shot; NO-OP until P1-T03 adds Alembic), `api`
(uvicorn `--reload`, `backend/app` mounted read-only), `worker` (idle placeholder until P1-T07),
`mailpit`, `web` (Vite dev server). `api`, `worker` and `migrate` share one image,
`opportunity-os-backend:local`, built by the `api` service (`docker compose build api`). Networks: `backend`
(db, migrate, api, worker, mailpit) and `frontend` (web, api). Only `migrate` receives the migrator credential
(`MIGRATOR_DATABASE_URL`); `api`/`worker` get `DATABASE_URL` for `app_api`/`app_worker` and an explicit
environment list (no `env_file`), so `POSTGRES_PASSWORD` and `APP_MIGRATOR_DB_PASSWORD` never reach them.
To send dev email to Mailpit set `EMAIL_ADAPTER=smtp`, `SMTP_HOST=mailpit`, `SMTP_FROM=no-reply@localhost`.

Host-side database work (P1-T03+): `docker compose up -d --wait db`, then in that shell only export
`MIGRATOR_DATABASE_URL=postgresql+psycopg://app_migrator:localdev@127.0.0.1:55432/opportunity` (alembic),
`DATABASE_URL=postgresql+psycopg://app_api:localdev@127.0.0.1:55432/opportunity` (a host-run api) and
`TEST_ADMIN_URL=postgresql+psycopg://postgres:localdev@127.0.0.1:55432/postgres` (test harness).
`DATABASE_URL` is for `app_api`/`app_worker` only: Settings refuses to start, in every environment,
when its user is `app_migrator` or `postgres` (userinfo or `?user=`), naming the variable only.

CI (P1-T04 `compose-smoke`): `docker compose -f compose.yaml -f compose.ci.yaml up -d --wait --build`
(or `COMPOSE_FILE=compose.yaml:compose.ci.yaml scripts/dev-up.sh`). `compose.ci.yaml` removes the api
source bind mount and `--reload`, so CI runs the code baked into the image.
