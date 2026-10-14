# Local deploy and application rollback

## Start / stop
```bash
cp -n .env.example .env          # local-only placeholder values
scripts/dev-up.sh                # docker compose up -d --wait --build; stops api+worker if up fails
curl -fsS localhost:8000/healthz # api; SPA http://localhost:5173; Mailpit http://127.0.0.1:8025
curl -fsS localhost:8000/readyz  # {"status":"ok"} only when alembic_version == the image's head
docker compose stop              # keeps the database volume
```
`docker compose down` removes containers but keeps the `db-data` volume. **`down -v` deletes the
database**; use it only on a stack nobody else uses (CI always ends with it).

For login and email to work locally the dev stack needs real (local) keys: `seal-keygen`,
`gate-key rotate`, a strong `LIMITER_PEPPER` (see `owner-cli.md`), then recreate api/worker.

## Deploy a new local build ("release")
1. `docker compose build api` (one image `opportunity-os-backend:local` for api, worker, migrate).
2. `docker compose run --rm migrate` (alembic upgrade head as `app_migrator`; exit 0 required).
3. `docker compose up -d --wait api worker` (recreates both on the new image).
4. `curl -fsS localhost:8000/readyz` returns ok.

In the dev form the api runs the bind-mounted `backend/app` with `--reload`, so its CODE follows
the working tree, not the image. The CI form (`-f compose.yaml -f compose.ci.yaml`) runs the
image's own code and is the one that models a real deploy.

## Application rollback (procedure)
Rollback = run the previous image against the current schema; no downgrade (ARCHITECTURE 9.4).
```bash
# before deploying, keep the current image under its commit SHA
docker tag opportunity-os-backend:local opportunity-os-backend:$(git rev-parse --short HEAD)
# roll back: point the services at the previous tag and recreate ONLY api and worker
docker tag opportunity-os-backend:<previous-sha> opportunity-os-backend:local
COMPOSE_FILE=compose.yaml:compose.ci.yaml docker compose up -d --wait --no-build --no-deps api worker
curl -fsS localhost:8000/healthz
```
Do not run `migrate` during a rollback. `/readyz` will be 503 if the rolled-back image predates
the newest migration (see below), unless that image supports and sets
`READYZ_ALLOW_DB_AHEAD=true` (then `ok` with a WARNING `readyz.db_ahead`;
`infra/staging/rollback.md`); `/healthz` and the API still serve. To return, re-tag the
newer image and repeat.

## Rehearsal status
- **On the owner's running dev stack: NOT RUN** (deliberately). The stack is shared with the
  owner (localhost:5173) and other agents; recreating api/worker would interrupt them, and in
  the dev form the api's code comes from the bind mount, so an image rollback there would not
  even change the API code. Rule followed: prefer NOT RUN over risk; no `down -v`, no data touched.
- **Isolated rehearsal: RUN 2026-10-14.** Scratch Postgres 17.11 (same digest) on its own Docker
  network with no host ports; images built from `git archive` of fe53770 (head 0007),
  17debba and e36fefa (head 0008); API containers with `APP_ENV=development`.
  Release A -> release B (migrate adds 0008) -> rollback to A without downgrade -> rollback to
  17debba -> roll forward. Result: every step `/healthz` 200 and `/api/v1/meta/features` 200;
  `/readyz` 200 except **503 after rolling back across migration 0008** (database ahead of the
  image's head). Full table and options: `infra/staging/rollback.md`. All scratch containers,
  the network, images and temp files were removed afterwards.
- ROADMAP Phase 1 exit 11 [S] part (rollback rehearsed on staging): BLOCKED on B-01/B-02.

## Reset the local database (destructive)
Only when nobody else uses the stack: `docker compose down -v && scripts/dev-up.sh`. Init
scripts (`infra/postgres/init-roles.sql`, `grants.sql`) run again on the empty volume.
