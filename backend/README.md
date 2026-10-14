# Backend (FastAPI)

Python 3.12, managed by [uv](https://docs.astral.sh/uv/). Layout follows `docs/ARCHITECTURE.md` section 4 and ADR 0009.

## Setup and checks

```bash
cd backend
uv sync --frozen
uv run ruff check . && uv run ruff format --check .
uv run mypy                     # app/ and migrations/ (mypy --strict)
uv run pytest -q --cov=app --cov-fail-under=80   # DB tests show "BLOCKED" skips without Postgres
```

## Run locally

```bash
# Do NOT use `--env-file ../.env` for the api: that file also holds POSTGRES_PASSWORD and
# APP_MIGRATOR_DB_PASSWORD (for Compose), which Settings refuses in every environment (P1-T03).
APP_ENV=development uv run uvicorn app.main:create_app --factory --port 8000
# with a database: add DATABASE_URL=postgresql+psycopg://app_api:localdev@127.0.0.1:55432/opportunity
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
`infra/postgres/init-roles.sql` then `infra/postgres/grants.sql`), `migrate` (one-shot `alembic upgrade head` as
`app_migrator`), `api`
(uvicorn `--reload`, `backend/app` mounted read-only), `worker` (idle placeholder until P1-T07),
`mailpit`, `web` (Vite dev server). `api`, `worker` and `migrate` share one image,
`opportunity-os-backend:local`, built by the `api` service (`docker compose build api`). Networks: `backend`
(db, migrate, api, worker, mailpit) and `frontend` (web, api). Only `migrate` receives the migrator credential
(`MIGRATOR_DATABASE_URL`); `api`/`worker` get `DATABASE_URL` for `app_api`/`app_worker` and an explicit
environment list (no `env_file`), so `POSTGRES_PASSWORD` and `APP_MIGRATOR_DB_PASSWORD` never reach them.
To send dev email to Mailpit set `EMAIL_ADAPTER=smtp`, `SMTP_HOST=mailpit`, `SMTP_FROM=no-reply@localhost`.

**Build first:** `docker compose build api` before `docker compose run --rm migrate` (migrate reuses the api
image with `pull_policy: never`; on a clean machine it otherwise fails with `No such image`).

Host-side database work (P1-T03+): `docker compose up -d --wait db`, then in that shell only export
`MIGRATOR_DATABASE_URL=postgresql+psycopg://app_migrator:localdev@127.0.0.1:55432/opportunity` (alembic),
`DATABASE_URL=postgresql+psycopg://app_api:localdev@127.0.0.1:55432/opportunity` (a host-run api) and
`TEST_ADMIN_URL=postgresql+psycopg://postgres:localdev@127.0.0.1:55432/postgres` (test harness).
`DATABASE_URL` is for `app_api`/`app_worker` only: Settings refuses to start, in every environment,
when its user is `app_migrator` or `postgres` (userinfo or `?user=`), naming the variable only.

CI (P1-T04 `compose-smoke`): `docker compose -f compose.yaml -f compose.ci.yaml up -d --wait --build`
(or `COMPOSE_FILE=compose.yaml:compose.ci.yaml scripts/dev-up.sh`). `compose.ci.yaml` removes the api
source bind mount and `--reload`, so CI runs the code baked into the image.

## Database, migrations and tests (P1-T03)

- `app/platform/db.py`: shared `MetaData` with the naming convention, `create_db_engine()` (QueuePool; on
  check-in every connection is rolled back, `RESET ALL` is run and committed, so no session `SET` or
  session `set_config` survives; SEC-DB-27) and `transaction()` (one explicit transaction; context only via
  `SELECT set_config('app.user_id', :v, true)`).
- `app/platform/migrate.py`: shipped migration head plus `/readyz` (`ok` only when the database answers as the
  runtime role and `alembic_version` equals the head; otherwise HTTP 503 `not_ready`, cause logged as an event).
- `alembic.ini`, `migrations/env.py` (URL only from `MIGRATOR_DATABASE_URL`, `compare_type=True`),
  `migrations/helpers.py` (`enable_user_rls`, `owner_policy`, `grant_app_roles`, `harden_definer_function`,
  `harden_invoker_function`, `as_owner`, `create_trigger` / `block_truncate` (always `ENABLE ALWAYS`),
  `create_view` (always `security_invoker`)), `migrations/versions/0001_baseline.py`.

```bash
docker compose up -d --wait db                       # from the repo root
cd backend
export MIGRATOR_DATABASE_URL=postgresql+psycopg://app_migrator:localdev@127.0.0.1:55432/opportunity
uv run alembic upgrade head && uv run alembic downgrade base && uv run alembic upgrade head && uv run alembic check
unset MIGRATOR_DATABASE_URL                          # a host-run api refuses to start while it is set
REQUIRE_DB_TESTS=1 TEST_ADMIN_URL=postgresql+psycopg://postgres:localdev@127.0.0.1:55432/postgres \
  uv run --env-file ../.env pytest tests/migrations -q
```

The DB harness (`tests/conftest.py`, DB section) uses the superuser URL only to create/drop scratch databases
(`oos_t_*`, owned by `app_migrator`) and to apply `infra/postgres/grants.sql` to each; all assertions connect
as `app_api`, `app_worker` or `app_migrator`. Without `TEST_ADMIN_URL` and the three `APP_*_DB_PASSWORD`
variables the DB tests are skipped with a `BLOCKED:` reason; `REQUIRE_DB_TESTS=1` (CI) turns that into a
failure. The SEC-DB-24 log probe reads the server log with `docker compose logs db` (override with
`TEST_DB_LOGS_CMD`). New migrations: `uv run alembic revision -m "..." --rev-id 0002_<name>`; a lint test
rejects `drop_*`, type changes and non-concurrent indexes in `upgrade()` without a
`# migration-lint: allow <rule> -- <plan>` annotation.

## Owner CLI admin operations (P1-T22A)

Admin HTTP routes stay disabled until admin TOTP exists (D8); until then the owner runs these
as `app_migrator` from their own machine (`MIGRATOR_DATABASE_URL` set, `DATABASE_URL` unset,
`APP_ENV` unset, `development` or `test`: the CLI refuses the API/worker runtime environment and
any other `APP_ENV`). Each write asks for confirmation (`--yes` skips it), runs one `cli_*`
definer (migrations 0008/0009) and appends one `audit_append_cli` event to the `system` chain;
the event id is printed. `--reason` is a code (`^[a-z][a-z0-9_]{0,63}$`), never free text. The
read-only commands (`source status`, `queue list`, `report list`) need no confirmation and are
audited as admin reads (`admin.sources_listed`, `admin.queue_listed`, `admin.reports_listed`,
details `{count}`).

```bash
cd backend
export MIGRATOR_DATABASE_URL=...   # app_migrator; never echoed
uv run python -m app.cli source status    # per source: enabled, owner_decision, last success/
#   error, consecutive failures, newest run status/outcome/times/item counts (migration 0009)
uv run python -m app.cli source disable --source jobicy --reason kill_switch
uv run python -m app.cli source enable --source jobicy --reason terms_reviewed   # refused by
#   ck_sources_enable_complete while the register entry is pending (D-001)
uv run python -m app.cli source edit --source jobicy --allowed-hosts jobicy.com,api.jobicy.com
#   step 1 prints the diff and a confirm token (applies nothing); step 2 within 5 minutes:
uv run python -m app.cli source edit --source jobicy --allowed-hosts jobicy.com,api.jobicy.com --confirm TOKEN
#   applying disables the source and resets owner_decision to pending
uv run python -m app.cli report list [--status open] [--limit 50]   # no reporter identity
uv run python -m app.cli report resolve --report ID --status resolved|dismissed --reason CODE
uv run python -m app.cli job takedown --job ID --reason CODE   # tombstone; delete or scrub+hide
uv run python -m app.cli queue list [--status dead|queued|running] [--limit 50]   # default dead;
#   id, type, status, attempts, last_error (Class:CODE), run_at; never payload or sealed secret
uv run python -m app.cli queue retry --job ID                   # dead -> queued, no secret restored
uv run python -m app.cli user suspend|unsuspend|revoke-sessions --email E
uv run python -m app.cli deletion cancel --request ID           # only while queued
uv run python -m app.cli deletion replay-ledger --file PATH     # restore runbook; idempotent
```

Exit codes: 0 done; 2 refused, nothing changed; 1 ledger replay finished but some entries
were not applied (`busy`: a job of that user was running, stop the worker and replay again;
`mismatch`: the entry's request id names another principal, investigate the ledger); 3 ledger
replay stopped by an error and was PARTIALLY APPLIED (the printed counts and the
`admin.deletion_ledger_replayed` summary event say how many principals were deleted; replay is
idempotent, so fix the cause and run it again). `replay-ledger` validates the whole file first,
then asks for confirmation showing the number of entries and of principals still present.

The `source edit --confirm` token is a typo and staleness guard (it binds the lists shown in
step 1 and the register state at that time, for 5 to 10 minutes), not an authorization: the
`app_migrator` credential is the authorization.

Audit actions and `details` keys: `app.cli_admin.AUDIT_DETAILS` (the P1-T22 HTTP routes must
emit the same). Deviations from the spec: docs/DECISIONS.md D-017.
