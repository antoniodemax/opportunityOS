# Staging: prepared, NOT provisioned (P1-T29)

Status: **prepared only. Nothing is created, no account exists, no provider CLI has been run.**
Staging is BLOCKED-ON-OWNER: B-01 (choose backend host + managed Postgres), B-02 (create
resources, push, branch protection), B-04 (email provider + sender domain), then B-05 (pooler
check) and B-08 (edge spike) on the chosen host. Budget is $0 (D-003): **if any step asks for a
card, stop** and record it in `docs/PROGRESS.md`.

Topology (ADR 0007, Proposed; ARCHITECTURE 9): static SPA on Vercel with an `/api/*` rewrite to
one backend container service (API), a worker (persistent or scheduled `--once`), managed
Postgres with TLS. Staging holds **synthetic data only** and registration stays **invite-only**
until the backup drill and the Kenya DPA assessment (D-005, B-09).

## Files

| File | Purpose | Checked by |
|---|---|---|
| `../vercel.json.template` | SPA build, `/api/*` rewrite (placeholder `__BACKEND_HOST__`), SPA fallback, security headers + HSTS | `scripts/staging-preflight.mjs` (parity with `src/security/csp.ts` and the API `HSTS_VALUE`) |
| `env.staging.example` | Variable names per service (`[api]`, `[worker]`, `[release]`, `[owner-cli]`), placeholders only, each tagged with its blocking decision | preflight (template mode; `--filled` for a private filled copy) |
| `bootstrap-roles.sql` | One-time role bootstrap by the owner with the provider admin credential; creates login roles WITHOUT passwords (set afterwards with psql `\password`, client-side SCRAM); includes `../postgres/grants.sql` unchanged; asserts the end state before COMMIT | preflight (static) + rehearsal on a scratch non-superuser admin (checklist, "Rehearsal evidence") |
| `pooler-check.sh` | B-05: transaction-local RLS context and role settings through the provider pooler; connection only via `PG*` env vars | rehearsed on a direct scratch connection only |
| `deploy.md` | One-step release: image by commit SHA, migrate as `app_migrator`, roll API + worker | |
| `rollback.md` | Redeploy previous tag; expand/contract rule; the `/readyz` caveat | rollback rehearsed on a scratch DB (see file) |
| `checklist.md` | Ordered pre-deploy checklist, every owner step tagged with its decision ID | |
| `../../.github/workflows/deploy-staging.yml.disabled` | Manual-only deploy skeleton; ships disabled (GitHub ignores the extension); deploy job fails BLOCKED until B-01/B-02 | actionlint on a temporary copy |

The image needs no separate "prod" stage: `backend/Dockerfile`'s final stage `runtime` is the
production image (non-root uid 10001, no dev deps, no secrets, no source mount). The plan's
`--target prod` verify command maps to `--target runtime`.

## (1) Resources needed (all UNVERIFIED free tiers; owner reads current terms first, B-01)

| Layer | Need | Candidates (from IMPLEMENTATION_PLAN P1-T29 table, unverified) | Cost target |
|---|---|---|---|
| SPA | static hosting, `vercel.json` headers + rewrites | Vercel Hobby (non-commercial terms, fine for staging only) | $0 |
| API | 1 container service from the backend image, HTTPS, secret store, deploy by image tag, release command | Render free web service, Koyeb free, Fly.io, Railway trial | $0, no card |
| Worker | persistent process, or a scheduler running `python -m app.worker --once` | same host (background worker or cron) | $0 |
| Postgres | PostgreSQL >= 16, TLS, `pgcrypto` trusted and not preinstalled, parameter group for logging settings, backups if any | Neon free, Supabase free (plain Postgres only), Render free Postgres | $0 |
| Email | SMTP with STARTTLS/implicit TLS, verified sender | Brevo / Resend / Mailgun free tiers (often need a domain) | $0; BLOCKED B-04 |
| Ledger storage | `DELETION_LEDGER_PATH` on storage not restored with the DB (a persistent disk or mounted bucket) | host persistent disk; object storage is Phase 2 | $0 |
| CI | GitHub Actions | public repo minutes | $0, spending limit stays $0 |

**Host not decided (B-01), so no host-specific config (render.yaml, fly.toml, ...) is written.**
Options to decide between, with what each would add here:
- Render: a `render.yaml` blueprint (web service + background worker + release command).
- Fly.io: `fly.toml` with `[deploy] release_command` and a `worker` process group.
- Koyeb / Railway: service definitions in their dashboards; release via a one-off job.
Decision criteria: ADR 0007 "Provider-neutral selection criteria". The choice is the owner's.

## (2) Secret list and where each lives

Only in the host's secret store of the service named; never in the repo, CI logs, images or chat.

| Variable | Class | Service(s) | Source |
|---|---|---|---|
| `CSRF_HMAC_SECRET` | S4 | api | `secrets.token_urlsafe(48)` |
| `LIMITER_PEPPER` | S4 | api, owner machine | `secrets.token_urlsafe(48)` (different value) |
| `TRUSTED_PROXY_SECRET` | S4 | api (+ edge, if B-08 shows the edge can add `X-Edge-Auth`) | `secrets.token_urlsafe(48)` |
| `K_GATE_CURRENT` | S4 | api only | `python -m app.cli gate-key rotate`, run ONLY in the owner's interactive shell (never a release command or CI step) |
| `EMAIL_SEAL_PUBLIC_KEY` | config (inventoried) | api | `python -m app.cli seal-keygen` |
| `EMAIL_SEAL_PRIVATE_KEY` | S4 | worker only | same command |
| `SMTP_USERNAME`, `SMTP_PASSWORD` | S4 | worker only | email provider (B-04) |
| `DATABASE_URL` (app_api) | S4 | api | bootstrap password |
| `DATABASE_URL` (app_worker) | S4 | worker | bootstrap password |
| `MIGRATOR_DATABASE_URL` (app_migrator) | S4 | release step + owner machine ONLY (SEC-SEC-06) | password set with psql `\password` after the bootstrap |
| provider admin credential | S4 | owner only (bootstrap, `\password`), passed via `read -rs PGPASSWORD`, never argv | provider |
| `ADMIN_EMAIL_ALLOWLIST` | config | owner machine | owner |

## (6) Cost table

Every line is $0 or the item is not created. Domain, paid backups, monitoring, paid email,
Claude API: [B$] BLOCKED-ON-BUDGET (D-003). Rule: **a card prompt = stop**.

## (7) Startup guards that hold on staging (enforced by `backend/app/platform/settings.py`)

`APP_ENV=staging` refuses: `DEBUG=true`, weak or equal `CSRF_HMAC_SECRET`/`LIMITER_PEPPER`,
`EMAIL_ADAPTER=outbox` (DEV-ONLY outbox refused), `SMTP_TLS=none`, `ADMIN_API_ENABLED=true`
(admin routes stay disabled until TOTP), `REGISTRATION_MODE=open` without the NFR-PRIV-4
attestation, non-https `ALLOWED_ORIGINS`/`PUBLIC_APP_URL`, missing `K_GATE_CURRENT` /
`EMAIL_SEAL_*`, a worker without `DELETION_LEDGER_PATH`, and in every environment a migrator or
superuser credential in the api/worker environment.

**Gap found while preparing, now addressed in the backend (option b):** the outbox is refused
outside development/test and `EMAIL_ADAPTER=smtp` requires a host, sender and (worker)
credentials, so before B-04 the API and worker could not start on staging. The backend now has
`EMAIL_ADAPTER=disabled` (`backend/app/email/disabled.py`): allowed in staging, refused in
production, needs no `SMTP_*` values, reports `features.email=false`; the worker sends nothing
(each `send_email` job goes `dead` with `EmailDisabled:EMAIL_DISABLED`). Consequence on
staging: new accounts can sign in but cannot verify (personalised routes answer
`403 EMAIL_NOT_VERIFIED`), password reset and deletion-status mails never arrive; only the
CLI-created admin (`create-admin`, verified at creation) gets past verification. Still open:
`env.staging.example` and `scripts/staging-preflight.mjs` expect `EMAIL_ADAPTER=smtp`, so a
`disabled` staging needs the template and preflight extended (not done here); options remain
(a) grant B-04 or (b) use `disabled`, the owner's choice.
