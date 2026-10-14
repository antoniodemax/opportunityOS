# Opportunity OS

AI-assisted career and technology intelligence command center (planned multi-user SaaS). The
agent researches, ranks, explains, drafts and organizes; **the user controls every application
submitted in their name**. Product brief: `docs/BRIEF.md`; requirements: `docs/PRD.md`.

Status: Phase 1 in progress, local only. Nothing is deployed; staging is prepared but not
provisioned (blocked on owner decisions B-01/B-02/B-04, `docs/DECISIONS.md`). Live Jobicy
ingestion is NOT authorized (D-001, B-03): only synthetic fixtures are ingested. Progress:
`docs/PROGRESS.md`.

## Stack
- Frontend: React 19, TypeScript, Vite, Tailwind 4 (repo root, `src/`).
- Backend: Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, PostgreSQL 17, a separate
  worker process (`backend/`, see `backend/README.md`).
- Local: Docker Compose (`compose.yaml`): db, migrate, api, worker, mailpit, web.

## Quick start (local)
Requires Docker with Compose v2.

```bash
cp -n .env.example .env          # local-only placeholder values, no real secrets
scripts/dev-up.sh                # build + docker compose up -d --wait
curl -fsS localhost:8000/healthz # API
curl -fsS localhost:8000/readyz  # ok once migrations are at head
```
SPA: http://localhost:5173 · Mailpit: http://127.0.0.1:8025 · Postgres: 127.0.0.1:55432.
Login and email need local keys first (`gate-key rotate`, `seal-keygen`, a strong
`LIMITER_PEPPER`, invites via `create-invite`): see `backend/README.md` and
`docs/runbooks/owner-cli.md`. Stop with `docker compose stop`; `docker compose down -v` also
DELETES the local database.

## Checks
```bash
npm run lint && npm run typecheck && npm test -- --run && npm run build
npm run test:headers && npm run size && npm run test:staging
cd backend && uv sync --frozen && uv run ruff check . && uv run mypy && uv run pytest -q
```
DB tests, CI-equivalent commands and the secret/dependency scans: `CLAUDE.md`, `backend/README.md`.

## Configuration
Every variable is listed with its rules in `.env.example` (local) and, per service, in
`infra/staging/env.staging.example` (staging names and placeholders only). Startup refuses
unsafe values outside development/test (`backend/app/platform/settings.py`). Secrets live only
in host secret stores, never in the repo.

## Documentation
- Architecture and decisions: `docs/ARCHITECTURE.md`, `docs/decisions/`, `docs/DECISIONS.md`
- Data and security: `docs/DATABASE_SCHEMA.md`, `docs/SECURITY.md`, `docs/DATA_INVENTORY.md`
- Operations: `docs/runbooks/` (local deploy/rollback, migrations, backup note, owner CLI,
  incidents) and `infra/staging/` (prepared staging config)
- Plan: `docs/ROADMAP.md`, `docs/IMPLEMENTATION_PLAN.md`
