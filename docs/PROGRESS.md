# Progress

**Current phase:** 1 (secure job-discovery vertical slice), IN PROGRESS. Phase 0 planning gate PASSED 2026-10-11.
**Date:** 2026-10-11

## Phase 0 closure (P1-T00)
- Planning docs written: PRD, ROADMAP, INTEGRATIONS, ARCHITECTURE, DATABASE_SCHEMA, API_SPEC, SECURITY, TEST_STRATEGY, IMPLEMENTATION_PLAN, ADRs 0001-0010, DECISIONS, DATA_INVENTORY, sources/jobicy.md, research/*.
- Independent reviews (fresh-context agents; "independent" = separate fresh-context agent + owner spot-check, which is still pending): (1) consistency, (2) security, (3) feasibility/compliance -> remediation D1-D12; (4) fresh security verification -> blocked on H-1 (forgeable identity under SQL compromise of app_api) and H-2 (free-target destructive definers) -> fixed (identity definers, HMAC context proof, request-derived delete_user); (5) re-review -> blocked on N-1 (raw tokens to worker) and N-2 (proof minting source) -> fixed (sealed-box email secrets, in-memory principal); (6) final re-review: VERDICT PASS, no unresolved Critical/High.
- Mechanical checks (scripted): requirement IDs, PRD traceability Design/Test coverage (110/110), endpoint IDs, section anchors, ADR numbers, APR-T/SEC IDs, B-xx IDs all resolve (see review 6 notes; false positives documented).
- `docs/REMEDIATION_PLAN.md` deleted (its decisions now live in the docs/ADRs); remaining mentions of it in docs are historical.
- Medium findings from review 6 (M-1 recipient lookup definer, M-2 session_touch ordering, M-3 worker queue tampering residual, M-4 RK-7/RK-17 owner surfacing, plus lows) are being fixed in docs; MUST land before P1-T09/T10.
- Owner spot-check of ADRs 0002-0006/0008 and owner decisions remain OPEN (see DECISIONS.md); silence is not acceptance.

## Phase 1 tasks
| Task | Status | Evidence |
|---|---|---|
| P1-T01 backend skeleton | DONE (reviewed RG1: accept after fixes, re-verified) | `cd backend && uv run ruff check . && uv run mypy app && uv run pytest -q --cov=app --cov-fail-under=80` -> 208 passed, 98.64% coverage (run by orchestrator 2026-10-11); staging start without secrets rc=1; unset APP_ENV rc=1. Doc follow-ups applied (APP_ENV naming, LIMITER_PEPPER, D-015, METHOD_NOT_ALLOWED, EP-META-01 body, OpenAPI local-only). |
| P1-T03A frontend scripts | DONE (verified by orchestrator) | lint/typecheck/test/build/size exit 0; size 68.54 kB gzip / 200 kB; test:e2e exits 1 NOT RUN (placeholder, D-002). Not yet independently reviewed (low risk; include in RG review of T04). |
| P1-T02 Compose + Postgres | IMPLEMENTED; review accept-with-fixes, F1-F10 applied and re-verified; fix re-review pending | see "T02 evidence" below; `up -d --wait` works (fallback not needed) |

## Verified environment
Linux, Claude Code 2.1.294, Node 22.22.2, npm 10.9.7, Python 3.12.3, uv 0.12.3, Docker 29.1.3 + Compose 2.40.3, gh authenticated. Repo `antoniodemax/opportunityOS` is PUBLIC: any push publishes all docs (push requires owner authorization B-02).
Agents: 11 files in `.claude/agents/` load via `claude -p --agent <name>`; not invocable by name in the session that created them (general-purpose agents read the role file instead).

## Known issues / blockers
- No push / staging / accounts authorized (B-01, B-02, B-04). Jobicy Terms unread (D-001, B-03): live ingestion disabled.
- D-002 (Vitest/Playwright) PROPOSED: frontend component/E2E tests BLOCKED. D-013 (SQL-compromise residual) and D-014 (PyNaCl) PROPOSED for owner.
- Kenya DPA items U-1..U-15 UNRESOLVED; registration invite-only, staging synthetic data only.
- Starlette testclient httpx deprecation warning (harmless now).
- Fluent software factory not found (ADR 0001). Duplicate plugin installs.

## Next task
P1-T02 (Docker Compose with Postgres, Dockerfile, env wiring) per docs/IMPLEMENTATION_PLAN.md, after it the T03 migrations/role bootstrap. Must include Postgres logging settings from review 6 (log_parameter_max_length=0 etc.) once the docs agent lands them.

## T03A evidence (P1-T03A, 2026-10-11)
- Scripts added to `package.json`: `typecheck` = `tsc -b`; `test` = `node --test "src/**/*.test.ts"` (node:test FALLBACK); `size` = `node scripts/check-bundle-size.mjs` (stdlib, gzip of initial JS from `dist/index.html`, budget 200 kB, `BUNDLE_BUDGET_KB` override); `test:e2e` = `node scripts/not-run.mjs Playwright`. No packages installed; `package-lock.json` unchanged.
- Choice recorded: Vitest is NOT installed because D-002 is still PROPOSED with no owner approval (B-10 NOT GRANTED). The plan's stated fallback (`node:test`) is used with one real test, `src/sanity.test.ts` (2 tests). Because node cannot import `App.tsx` (asset/JSX imports), the test asserts on module source (default export of `App`, `main.tsx` renders it); it is weaker than the plan's "app module exports" check and is replaced by a real component test when Vitest is approved (T13).
- EXCEPTION 1: `npm run test:e2e` is a PLACEHOLDER; prints `NOT RUN: Playwright not approved/installed (DECISIONS.md D-002)` and exits 1. Unblocker: owner approves D-002 (Playwright + axe), config arrives in T26/T27. CI job must report BLOCKED.
- Unit tests are real (not an exception) but run under `node:test`; component/DOM/a11y tests remain BLOCKED until Vitest + Testing Library are approved.
- Results: `npm ci` ok; `npm run lint` 0; `npm run typecheck` 0; `npm test -- --run` 0 (2 pass); negative control (renamed the default export) made `npm test` exit 1, restored to 0; `npm run build` 0; `npm run size` 0 (68.54 kB gzip of 200 kB); `npm run test:e2e` exit 1 with NOT RUN message; `npm audit --audit-level=high` 0 (0 vulnerabilities).

## T02 evidence (P1-T02, 2026-10-11, devops-release-engineer role; NOT yet independently reviewed)
Files: `compose.yaml`, `backend/Dockerfile`, `backend/.dockerignore`, `.dockerignore`, `infra/postgres/init-roles.sql`, `infra/postgres/README.md`, `scripts/dev-up.sh`, `.env.example` (Compose section), `backend/README.md` (Compose section), and `vite.config.ts` (OUT OF T02 FILE LIST: added the `/api` dev proxy, target from `API_PROXY_TARGET`, default `http://127.0.0.1:8000`; needs frontend-engineer ack).
Versions: Docker 29.1.3 (server and client), Docker Compose 2.40.3+ds1-0ubuntu1~24.04.1.
Images (pulled for real, pinned tag@digest in the files):
- `postgres:17.11-bookworm@sha256:3645570cccdfa447589da9f57dd740faa29b30938e861289a5574b6ca6b03826` (server reports PostgreSQL 17.11 (Debian 17.11-1.pgdg12+2)); replaced the first candidate `17.6-bookworm@sha256:f3bd19c6...` after review F4. Managed-host major still undecided (B-01): same-major risk stays open.
- `python:3.12.13-slim-bookworm@sha256:4766d8b510c428e595d74b9cc5bbb2fae8e26316fffb4adc89908d79aacd58a2`; `ghcr.io/astral-sh/uv:0.12.3@sha256:2d890623d310b57771ce840f0da5eed5fc6d657da05ffaa45d82797b53fa3abc`; `node:22.22.2-bookworm-slim@sha256:9f6d5975c7dca860947d3915877f85607946403fc55349f39b4bc3688448bb6e`; `axllent/mailpit:v1.29.0@sha256:0f93f36075f5f6fe428655d94299dda59b9a533d3fe9ce62909a72ac6fe455a9`.
Verify (clean volume, run 2026-10-11T18:23:39Z):
- `docker compose config -q` -> rc 0 (with `.env`); without `.env` -> rc 1 `required variable APP_ENV is missing a value: APP_ENV is required; run cp .env.example .env` (intended: no silent fallback).
- `cp -n .env.example .env && docker compose up -d --wait db` -> `opportunity-os-db-1 Healthy`, rc 0.
- `docker compose run --rm migrate` -> `migrate: NO-OP until P1-T03 adds Alembic (documented in IMPLEMENTATION_PLAN P1-T02)`, rc 0 (documented no-op before T03).
- `docker compose build api worker` -> `api Built`, `worker Built`, rc 0.
- **`--wait` proof (D12): `docker compose up -d --wait` WORKS with the exited one-shot `migrate`.** Output: `migrate-1 Exited`, api/db/mailpit/web/worker `Healthy`, rc 0 (also run directly before `scripts/dev-up.sh`, rc 0, 12.7 s). Negative control: migrate overridden to `sys.exit(1)` -> `service "migrate" didn't complete successfully: exit 1`, rc 1. FALLBACK NOT NEEDED; single form = `docker compose up -d --wait` (wrapped by `scripts/dev-up.sh`, which adds `--build` and creates `.env` if missing). T04 compose-smoke, T27, T30 use this form.
- `curl -fsS localhost:8000/healthz && curl -fsS localhost:5173/ -o /dev/null` -> `{"status":"ok"}`, rc 0. Also: `/api/v1/meta/features` 200 direct and 200 through the Vite proxy on :5173; Mailpit UI 200.
- `docker compose ps`: db `127.0.0.1:55432->5432`, api `127.0.0.1:8000`, web `127.0.0.1:5173`, mailpit `127.0.0.1:8025` (SMTP 1025 internal only), worker idle placeholder (`worker: NOT IMPLEMENTED until P1-T07; idling`).
- `docker compose down -v` -> volume and network removed, rc 0; `docker ps` shows no opportunity-os containers. `git check-ignore .env` -> `.env`.
Extra checks:
- Non-root: api/worker/migrate image uid 10001 (`app`), `/app` not writable, no dev deps in the venv, no secret env in the image; web uid 1000 (`node`); mailpit uid 65534; db server runs as `postgres` (compose `user: postgres`, uid 999).
- Env isolation: api env has 0 matches for `MIGRATOR|POSTGRES_PASSWORD|APP_MIGRATOR`; worker has 0 for `MIGRATOR|POSTGRES_PASSWORD|CSRF|PEPPER`.
- Roles (from `pg_roles`): `app_migrator`, `app_api`, `app_worker` LOGIN; six `*_owner` NOLOGIN; none superuser/BYPASSRLS/CREATEROLE/CREATEDB; `app_api`/`app_worker` members of no role; `opportunity` owned by `app_migrator`, `datacl {=c/app_migrator,...}` (TEMPORARY revoked from PUBLIC); per-role timeouts present in `pg_db_role_setting`. `app_api` login from host on 127.0.0.1:55432 works.
- Postgres logging: `SHOW` returns `log_parameter_max_length=0`, `log_parameter_max_length_on_error=0`, `log_statement=none`, `log_min_duration_statement=-1`. Bound-parameter test (`SELECT $1::int` bound to a marker, failing): log CONTEXT shows `parameter $1 = '...'` (redacted). `app_api` `SET log_parameter_max_length=-1` -> `permission denied`. No `localdev` string in db logs.
- Unchanged baselines after the change: backend `uv run pytest -q` 208 passed; `npm run lint` 0, `npm run typecheck` 0, `npm run build` ok.
Residual risks (for the T02/T03 security review gate):
- R1: Postgres type-conversion error MESSAGES still echo the input value (`invalid input syntax for type integer: "<value>"`) and `log_min_error_statement=error` logs the failing statement text (no parameters). Parameter logging is off as required, but values can still reach the server log through error text. Options: `log_min_error_statement=panic`, app-side validation before SQL; owner/security decision.
- R2: `log_parameter_max_length_on_error` is user-settable, so a session (including a compromised `app_api`) can raise it for itself; `log_parameter_max_length` is superuser-only.
- R3: a failed `migrate` on re-run of `up -d --wait` returns rc 1 but already-running api/worker containers from an earlier `up` keep running.
- R4: `.env` (host) contains `APP_MIGRATOR_DB_PASSWORD`/`POSTGRES_PASSWORD`; `uv run --env-file ../.env` on the host loads them into a host-run api (local placeholders only; Settings ignores them).
- R5: `app_migrator` is not a member of the owner roles; `ALTER FUNCTION ... OWNER TO <owner>` needs that or superuser (P1-T03 decision).
- R6: `--reload` api bind-mounts `backend/app` read-only, so compose runs working-tree code rather than the image's copy; CI compose-smoke should be aware.

### T02 review fixes F1-F10 (applied 2026-10-11, re-verified run 2026-10-11T18:35:51Z; not committed)
- F1: db also runs `-c log_error_verbosity=terse -c log_min_error_statement=panic`; documented in `infra/postgres/README.md`, DATABASE_SCHEMA 2.1 logging bullet, SECURITY and TEST_STRATEGY SEC-DB-24 (now includes a forced constraint failure with a bound marker), IMPLEMENTATION_PLAN P1-T02 design/acceptance and the P1-T29 parameter checklist. Supersedes R1 above, except the residual below.
- F2: `init-roles.sql` pins `ALTER ROLE app_api/app_worker SET log_parameter_max_length_on_error = 0` (R2 now mitigated per role; pool `RESET ALL` is P1-T03).
- F3: host guidance (.env.example, backend/README.md) uses `MIGRATOR_DATABASE_URL` for alembic, `DATABASE_URL` for app_api only. Settings (`database_url: SecretStr | None`) refuses in EVERY environment a `DATABASE_URL` whose user (userinfo, percent-decoded, case-insensitive, or `?user=`) is `app_migrator` or `postgres`; message names the variable only. Test-first: 57 new tests failed before the change, then 265 passed.
- F4: `postgres:17.11-bookworm` pulled (digest above) and pinned; all mentions updated.
- F5: `backend/.dockerignore` adds `**/.env`, `**/.env.*`, `**/.venv`.
- F6: `compose.ci.yaml` removes the api bind mount (`volumes: !reset []`) and `--reload`; for T04 compose-smoke: `docker compose -f compose.yaml -f compose.ci.yaml up -d --wait --build`. Supersedes R6 for CI.
- F7: networks `backend` (db, migrate, api, worker, mailpit) and `frontend` (web, api).
- F8: `REVOKE TEMPORARY ON DATABASE opportunity FROM app_migrator` (as owner it could re-grant itself: hygiene, not a boundary).
- F9: `scripts/dev-up.sh` runs `docker compose stop api worker` when `up` exits non-zero (supersedes R3).
- F10: api/worker/migrate share `opportunity-os-backend:local`; only `api` declares `build`, worker/migrate use `pull_policy: never` (three services building one tag in parallel fails with `image ... already exists` on Compose 2.40.3). Consequence: on a clean checkout `docker compose run --rm migrate` before any build fails with `No such image: opportunity-os-backend:local` (observed); `docker compose build api` must come first (`up` builds it itself: observed `api Built` then all healthy with the image absent). Vite proxy key is now `'/api/'`.
Re-verify outputs (actual):
- `docker compose config -q` rc 0; `docker compose up -d --wait db` Healthy rc 0; `docker compose build api worker` -> `api Built` rc 0; `docker compose run --rm migrate` -> NO-OP message rc 0; `scripts/dev-up.sh` -> api/db/mailpit/web/worker Healthy, migrate Exited, rc 0; `curl -fsS localhost:8000/healthz && curl -fsS localhost:5173/ -o /dev/null` -> `{"status":"ok"}` rc 0; `/api/v1/meta/features` through the web proxy 200; `git check-ignore .env` -> `.env`.
- `SHOW` (as postgres and as app_api): `log_parameter_max_length` 0, `log_parameter_max_length_on_error` 0, `log_statement` none, `log_error_verbosity` terse, `log_min_error_statement` panic.
- `pg_db_role_setting`: app_api `{lock_timeout=3s,idle_in_transaction_session_timeout=30s,statement_timeout=15s,log_parameter_max_length_on_error=0}`; app_worker `{lock_timeout=3s,idle_in_transaction_session_timeout=60s,statement_timeout=120s,log_parameter_max_length_on_error=0}`.
- `has_database_privilege(<role>, 'opportunity', 'TEMP')`: app_migrator f, app_api f, app_worker f; `datacl {=c/app_migrator,app_migrator=Cc/app_migrator}`.
- Log probe: unique violation with bound `UNIQUE_MARKER_7f3a` and CHECK violation with bound `CHECK_MARKER_9c1e` -> server log has only the primary lines (`duplicate key value violates unique constraint "probe_email_key"`, `new row for relation "probe" violates check constraint "probe_n_check"`); marker counts 0, `DETAIL` 0, `STATEMENT` 0, `parameters:` 0, `localdev` 0. The client still receives DETAIL (the API must map DB errors to generic codes). RESIDUAL confirmed: `SELECT $1::uuid` bound to `TYPE_MARKER_42` logs `invalid input syntax for type uuid: "TYPE_MARKER_42"` (count 1), so the app validates types before SQL.
- Networks: from web, `db` and `mailpit` unresolvable (`EAI_AGAIN`), `http://api:8000/healthz` ok; api resolves db. api env 0 matches for `MIGRATOR|POSTGRES_PASSWORD`; api uid 10001.
- `docker compose -f compose.yaml -f compose.ci.yaml up -d --wait` -> api recreated, all Healthy, migrate Exited, rc 0; api container mounts=0, cmd without `--reload`; healthz ok.
- F9 negative: `COMPOSE_FILE=compose.yaml:<override with migrate exit 1> scripts/dev-up.sh` -> `service "migrate" didn't complete successfully: exit 1`, `dev-up: 'docker compose up' failed (exit 1); stopping api and worker`, rc 1; api/worker not running afterwards.
- Backend: `uv run ruff check .` All checks passed; `ruff format --check` 21 files formatted; `mypy app` no issues (10 files); `pytest -q --cov=app --cov-fail-under=80` 265 passed, 98.28%. Frontend: `npm run lint` 0, `npm run typecheck` 0, `npm run build` ok.
- `docker compose down -v` rc 0: no opportunity-os containers, volumes or networks left.
