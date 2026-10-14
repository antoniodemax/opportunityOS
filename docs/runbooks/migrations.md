# Migration policy

Source of truth: DATABASE_SCHEMA section 11, ADR 0004/0006, `backend/README.md`.

## Rules
1. **New revisions only.** A revision that exists in `backend/migrations/versions/` is never
   edited, renamed or deleted. `backend/tests/migrations/test_migration_freeze.py` pins each
   frozen file by SHA-256 (0001 to 0008 today) and fails on an in-place edit, a missing file, or
   an unfrozen revision inserted before the newest frozen one. After a new revision is
   committed, ADD its hash to `FROZEN`; never update an existing hash.
2. Create: `cd backend && uv run alembic revision -m "..." --rev-id 00NN_<name>`; history stays
   linear with one head (`test_single_head_and_linear_history`).
3. **Expand/contract.** A release never contains a migration the previous release's code cannot
   run against. Destructive changes are split: add (N), write both/backfill (N), switch reads
   (N+1), drop (N+2). `migration_lint` rejects `drop_*`, type changes and non-concurrent index
   creation in `upgrade()` unless annotated `# migration-lint: allow <rule> -- <plan reference>`.
4. Hand-written SQL for triggers, functions, policies and grants lives in the migration; catalog
   and privilege-matrix tests assert it. New columns need a DATA_INVENTORY entry.
5. Migrations run ONLY as `app_migrator`, ONLY in the release step (compose `migrate`, staging
   release step, or the owner's shell). The API/worker refuse to start with the migrator URL.

## Verification (local)
```bash
docker compose up -d --wait db
cd backend
export MIGRATOR_DATABASE_URL=postgresql+psycopg://app_migrator:localdev@127.0.0.1:55432/opportunity
# on a SCRATCH database only (the test harness creates oos_t_* databases itself):
REQUIRE_DB_TESTS=1 TEST_ADMIN_URL=postgresql+psycopg://postgres:localdev@127.0.0.1:55432/postgres \
  uv run --env-file ../.env pytest tests/migrations -q
unset MIGRATOR_DATABASE_URL
```
The suite covers empty -> head, downgrade rehearsal with identical catalog after re-upgrade,
`downgrade base` -> `upgrade head` via the CLI, drift (`alembic check`), freeze and lint. The
previous-release upgrade test is NOT RUN until a `v*` release tag exists.
Do not run `alembic downgrade` against the shared dev database `opportunity`.

## Downgrade rules
- Every revision has a `downgrade()`; it is rehearsed by the migration tests on scratch
  databases, and on staging only [S] (blocked on B-01/B-02).
- Production/staging rollback is an image redeploy, not a downgrade (`infra/staging/rollback.md`).
- A downgrade on a database with real data is a last resort: owner go-ahead, a fresh dump
  first, and a written reason. Downgrades drop what the upgrade created, including data.
- Readiness caveat: after rolling the image back across a migration `/readyz` is 503 until the
  image head matches again (rehearsed; see the rollback runbook), unless the rolled-back image
  has the opt-in `READYZ_ALLOW_DB_AHEAD=true` (ready + WARNING `readyz.db_ahead`).
