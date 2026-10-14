# Staging pre-deploy checklist (P1-T29)

Every item that needs the owner carries its decision ID. Nothing here has been done on a real
host. Tick items only with recorded evidence (command + output) in `docs/PROGRESS.md`.

## A. Owner decisions before anything is created
- [ ] A1 [B-01] Host + managed Postgres chosen after reading current free-tier terms (no card).
- [ ] A2 [B-02] Authorization to create the staging accounts/resources and push.
- [ ] A3 [B-04] Email provider and sender, OR the owner accepts `EMAIL_ADAPTER=disabled` on
      staging (no mail at all; accounts cannot verify; see README "Gap found"). The outbox stays
      refused. The template shows smtp; for disabled set `EMAIL_ADAPTER=disabled` in [api] and
      [worker] and remove every `SMTP_*` line (the preflight enforces both cases).
- [ ] A4 [D-003] Confirm every resource is $0 and no card was requested. Card prompt = stop.
- [ ] A5 [D-005/B-09] Staging stays synthetic-data-only and invite-only.

## B. Local validation (no network; can be run any time)
- [ ] B1 `node scripts/staging-preflight.mjs` exits 0 (templates, header parity, bootstrap SQL).
- [ ] B2 `node --test scripts/staging-preflight.test.mjs` passes.
- [ ] B3 Owner fills a PRIVATE copy of `env.staging.example` OUTSIDE the repo, then
      `node scripts/staging-preflight.mjs --filled <path>` exits 0. The copy is deleted after
      the values are in the host secret stores.
- [ ] B4 Filled `vercel.json` (backend host substituted): `--vercel-filled <path>` exits 0.
- [ ] B5 gitleaks over the tree and history is clean (command in CLAUDE.md).

## C. Managed Postgres bootstrap [B-01, B-02; owner runs with the provider admin credential]
- [ ] C1 PostgreSQL >= 16; TLS required; note the region.
- [ ] C2 Parameter group BEFORE any role/password statement (so `CREATE ROLE ... PASSWORD`
      is never logged): `log_statement=none`, `log_duration=off`,
      `log_min_duration_statement=-1`, `log_min_duration_sample=-1`,
      `log_parameter_max_length=0`, `log_parameter_max_length_on_error=0`,
      `log_error_verbosity=terse`, `log_min_error_statement=panic` (same as `compose.yaml`).
      If the provider does not allow one of these: record it and stop for an owner decision.
- [ ] C3 `pgcrypto` NOT installed in the app database and available as a TRUSTED extension
      (the bootstrap refuses otherwise; migration 0001 installs it into schema `ext`).
- [ ] C4 Connection via libpq env only (`PGHOST PGPORT PGDATABASE PGUSER PGSSLMODE`,
      `read -rs PGPASSWORD && export PGPASSWORD`, plus `APP_DB_NAME`); run
      `psql -X -v ON_ERROR_STOP=1 -f infra/staging/bootstrap-roles.sql`. Exit 0 means the
      in-transaction end-state assertion passed (no superuser/bypassrls/createdb/createrole
      role, owner `app_migrator`, PUBLIC has no TEMPORARY, admin holds neither USAGE nor SET
      of any application role, app_api/app_worker members of no role). No password is sent.
      Then, interactive psql as the admin: `SET password_encryption = 'scram-sha-256';`
      `\password app_migrator`, `\password app_api`, `\password app_worker`: three
      DIFFERENT generated values (e.g. `openssl rand -base64 33`), >= 24 characters, kept in
      the owner's password manager. The owner checks length/distinctness with
      `staging-preflight.mjs --filled` (B3) before typing them into the stores.
- [ ] C5 `SHOW` as `app_api` and `app_worker`: `log_parameter_max_length_on_error=0`,
      timeouts 15s/3s/30s (api) and 120s/3s/60s (worker); server-level logging values as C2.
- [ ] C6 Re-asserting `infra/postgres/grants.sql` later as a NON-superuser admin needs the
      same temporary `GRANT app_migrator TO CURRENT_USER WITH INHERIT TRUE, SET TRUE` and
      `ALTER ROLE app_migrator CREATEDB` (then revoke both), exactly as the bootstrap does.
- [ ] C7 First release step: `alembic upgrade head` as `app_migrator` succeeds. Then the
      owner, in their own interactive shell (`APP_ENV` unset, `MIGRATOR_DATABASE_URL` set,
      `DATABASE_URL` unset), runs `python -m app.cli gate-key rotate` once and types the printed
      `K_GATE_CURRENT` into the API store. NEVER as a platform release command or CI step.

## D. Host-dependent spikes (M1.1)
- [ ] D1 [B-05] `POOLER_DATABASE_URL=<app_api via pooler> infra/staging/pooler-check.sh 50`
      exits 0; record host, pooler mode, output. On FAIL: use the direct (non-pooled) URL
      for the api/worker, or stop; ADR 0004 stays Proposed for this host.
- [ ] D2 [B-08] `Set-Cookie: __Host-session; Secure; HttpOnly; SameSite=Lax; Path=/` survives
      the `/api/*` rewrite unchanged.
- [ ] D3 [B-08] Proxy request timeout measured (login with Argon2 + cold start must fit).
- [ ] D4 [B-08] Whether the edge can add `X-Edge-Auth` to proxied requests. Plain
      `vercel.json` rewrites are not known to add request headers (unverified); if not,
      leave `TRUSTED_PROXY_SECRET` unset: per-IP limits are OFF and `/meta/features` says so.
- [ ] D5 [B-08] Edge header precedence: `/` responses carry exactly the template headers;
      `/api/*` responses keep the API's own CSP/Referrer-Policy and gain only HSTS.
- [ ] D6 `/readyz` and `/healthz` not forwarded via the public SPA origin (the rewrite only
      forwards `/api/*`). Note: `GET <spa>/readyz` returns the SPA `index.html` with 200 via the
      fallback, so check the BODY (HTML, not `{"status":...}`). The backend host's own URL is
      reachable only by the health check if the platform allows restricting it, else recorded
      as residual.
- [ ] D7 Health check path decided (see `rollback.md` readiness caveat).

## E. Deploy and after
- [ ] E1 Follow `deploy.md`. E2 Rollback drill per `rollback.md` on staging [S] (ROADMAP
      Phase 1 exit 11 staging part). E3 Header test against staging (SEC-HDR-01..03, B-08).

## Rehearsal evidence (local, 2026-10-14; no provider involved)
Second round after the independent review (same setup, plus the admin role configured with
`createrole_self_grant = 'set, inherit'` as some providers do):
- Final file: exit 0 with roles created without passwords; `\password` for the three roles
  (exit 0 each) stored `SCRAM-SHA-256$` verifiers; `app_api` logs in; migrate exit 0, 8
  revisions; pooler-check (direct, `PG*` env only) PASS 1/2/4, exit 0.
- Negative control: the same file WITHOUT `SET LOCAL createrole_self_grant = ''` failed at
  the end-state assertion (`the admin holds privileges or SET of an application role`), exit 3,
  0 application roles left (rolled back). An earlier assertion that checked only
  `app_migrator` let this case COMMIT; it now checks every application role.
- Wrong `APP_DB_NAME`: refused, exit 3. pooler-check: as `app_worker` FAIL 4 exit 1; wrong
  password exit 3 (psql failure reported); missing `PGUSER` exit 2; `PGSSLMODE=disable`
  without the rehearsal flag exit 2.

First round:
Scratch container `postgres:17.11-bookworm` (same digest as `compose.yaml`) on its own Docker
network, no host ports, with a NON-superuser admin (`CREATEROLE CREATEDB`, owner of the app
database) standing in for a managed provider admin. Scratch container, network and images were
removed afterwards.
- First run FAILED as written with SET-only membership: `grants.sql:34: ERROR: permission
  denied to change default privileges`, and `REVOKE TEMPORARY ... FROM PUBLIC` emitted
  `WARNING: no privileges could be revoked` (silently ineffective). The transaction rolled
  back (no roles left). Fixed by the temporary `INHERIT TRUE, SET TRUE` membership.
- Fixed run: exit 0; 9 roles, none superuser/bypassrls/createdb/createrole; database owner
  `app_migrator`; `temp_public=f`; admin keeps only the PG16 implicit ADMIN-only membership
  (inherit f, set f). `alembic upgrade head` with the backend image as `app_migrator`: exit 0,
  8 revisions, `alembic_version=0008_admin_ops`, `pgcrypto` in schema `ext`.
- Refusals, each exit 3 with nothing changed: roles already exist; `pgcrypto` preinstalled;
  password env unset; short/shared passwords (the last two belonged to the first-round
  design that read passwords via `\getenv`; that design was removed after the review). (An earlier draft used `\quit 3`, which psql
  ignores and exited 0; replaced by `RAISE EXCEPTION` under `ON_ERROR_STOP`.)
- `pooler-check.sh` on a DIRECT connection (no pooler): PASS 1, 2 (20 rounds), 4; INFO 3 with
  20 distinct backends; negative control as `app_worker` -> FAIL 4 (exit 1); no URL -> exit 2.
  The leak detection of check 2 has not been exercised against a real leaking pooler.
