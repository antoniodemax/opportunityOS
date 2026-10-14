# Staging rollback (prepared; NOT RUN on staging: blocked on B-01/B-02)

Rule (ADR 0007, ARCHITECTURE 9.4): **rollback = redeploy the previous image tag** to the API and
the worker. No downgrade in the normal path; migrations are expand/contract, so the previous
code runs against the newer schema. Downgrades are written but rehearsed only off-production
(`docs/runbooks/migrations.md`).

## Steps
1. Identify the previous good SHA (recorded in `docs/PROGRESS.md` deploy log).
2. Roll the API to that tag, then the worker. Do NOT run the release step.
3. Verify `/healthz` and real reads (`/api/v1/meta/features`, a logged-in page).
4. Record the rollback, the reason and the SHAs.

## Caveat proven by the rehearsal: `/readyz` after rolling back across a migration
`/readyz` returns `ok` only when `alembic_version` EQUALS the image's shipped head
(`backend/app/platform/migrate.py`). After rolling back from a release that added a migration,
the database is AHEAD of the old image, so `/readyz` returns **503 not_ready** while the app
itself serves requests normally. If the platform health check uses `/readyz`, the rollback
deploy will be marked unhealthy and may be refused or restarted in a loop.

Rehearsal (2026-10-14, isolated scratch Postgres 17.11 and images built from `git archive` of
each commit; the owner's running stack was not touched; `APP_ENV=development` for the API):

| Step | Image | DB revision | /healthz | /readyz | /api/v1/meta/features |
|---|---|---|---|---|---|
| release A | fe53770 | 0007_privacy | 200 | 200 | 200 |
| release B (migrate adds 0008) | e36fefa | 0008_admin_ops | 200 | 200 | 200 |
| rollback B -> A, no downgrade | fe53770 | 0008_admin_ops | 200 | **503** | 200 |
| rollback to 17debba (same head as B) | 17debba | 0008_admin_ops | 200 | 200 | 200 |
| roll forward | e36fefa | 0008_admin_ops | 200 | 200 | 200 |

Options for the owner/backend (not decided here): (a) platform health check on `/healthz` and
`/readyz` used only as a deploy gate for forward releases; (b) the opt-in below; (c) accept that
a rollback across a migration is a manual, health-check-overridden operation.

**Opt-in (backend, RG5 follow-up): `READYZ_ALLOW_DB_AHEAD=true`** on the API of the image you
roll back TO. With it, a database whose revision the image does not know (the database is
ahead) is reported `ok` and the API logs a WARNING event `readyz.db_ahead` on each probe
evaluation; an empty database or a known OLDER revision is still 503. Default `false` keeps the
strict behaviour above. It only exists in images built from the commit that added it (migration
0009 onward); older images (like `fe53770` in the rehearsal) do not read it, so rolling back to
them still needs the health check switched to `/healthz` for that deploy. Set it only for the
rollback deploy and remove it on the next forward release. Unit/DB tests:
`backend/tests/migrations/test_readyz_db.py`; NOT RUN on staging.

## When the previous code CANNOT run on the new schema
That is a broken expand/contract release. Fix forward with a new revision; a downgrade on
staging is a last resort, run as `app_migrator` (`alembic downgrade <rev>`), after a `pg_dump`
if the provider allows it, and only with the owner's go-ahead.
