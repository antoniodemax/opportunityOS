# Staging deploy (prepared; NOT RUN: blocked on B-01, B-02, B-04)

One release = one image, tagged with the full commit SHA, used by three things: the release
step (migrate), the API service and the worker. Steps are written provider-neutrally; the
provider-specific commands are filled in once B-01 picks the host.

## Preconditions (each is a hard stop)
1. `infra/staging/checklist.md` sections A to D are ticked for this host.
2. CI is green on the commit (`ci` and `security` workflows) [B-02 for pushes/CI on `main`].
3. `node scripts/staging-preflight.mjs --filled <private filled env copy>` exits 0.
4. The release contains no migration that the previous release's code cannot run against
   (expand/contract, `docs/runbooks/migrations.md`).

## Steps
1. Build: `docker build -t <registry>/opportunity-os-backend:<sha> backend` (final stage
   `runtime`). Smoke: `docker run --rm <image> python -c "import app"`.
   Registry choice and push are B-02.
2. Release step (one-shot, the only SERVICE with `MIGRATOR_DATABASE_URL`):
   `alembic upgrade head` with the `[release]` environment. Exit code non-zero = stop; nothing
   else is rolled. The release step runs migrations and nothing else.
   On the very first release ONLY: the owner runs `python -m app.cli gate-key rotate` from
   their own interactive shell (`[owner-cli]` environment: `APP_ENV` unset,
   `MIGRATOR_DATABASE_URL` set, `DATABASE_URL` unset) and types the printed `K_GATE_CURRENT`
   into the API secret store. **Never** as a platform release command, a CI step or any other
   non-interactive job: the key would be written to release/CI logs.
3. Roll the API service to `<sha>` with the `[api]` environment; wait until the platform health
   check on `/readyz` passes (it is `ok` only when `alembic_version` equals this image's head).
4. Roll the worker to `<sha>` with the `[worker]` environment (or update the scheduled
   `python -m app.worker --once` job). The worker drains in-flight work on SIGTERM (30 s).
5. Post-deploy checks (B-08 spike items on the first deploy): `GET /api/v1/meta/features` via
   the SPA origin; response headers on `/` match `infra/vercel.json.template`; login sets
   `__Host-session` through the rewrite. `/readyz` on the SPA origin is answered by the SPA
   fallback (`index.html`, HTTP 200), so a 200 there proves nothing: check that the BODY is
   the SPA, not `{"status": ...}`, and check the backend's own origin separately (D6).
6. Record SHA, time, migration revision and the check results in `docs/PROGRESS.md`.

Never: run migrations from the API or worker, give either the migrator URL, deploy with
`APP_ENV` other than `staging`, run the owner CLI anywhere but the owner's interactive shell,
or load real-user data (D-005).
