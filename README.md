<p align="center">
  <img src="public/logo.svg" alt="Opportunity OS" width="260">
</p>

<p align="center">
  A personal job search dashboard for Kenya, East Africa and remote roles.<br>
  It finds jobs, ranks them against your profile and explains every match. You decide every application.
</p>

<p align="center">
  <a href="https://opportunityos-five.vercel.app"><strong>Live demo</strong></a>
  &nbsp;|&nbsp;
  <a href="#run-it-locally">Run it locally</a>
  &nbsp;|&nbsp;
  <a href="docs/ARCHITECTURE.md">Architecture</a>
</p>

![Overview dashboard](docs/screenshots/overview.png)

## What it does

- **Ranks jobs by fit.** Each job gets a 0 to 100 score built from skills, work arrangement and salary. The score shows which skills matched, which are missing, and the exact line in the posting it came from.
- **Checks eligibility honestly.** "Remote, US only" is marked *Not eligible* for someone in Kenya. When a posting doesn't say where applicants can live, the result is *Unknown*, never a guess.
- **Keeps you in control.** There is no auto-apply. The app links you to the employer's own page, and opening it never counts as applying. A server-side approval gate for future drafting features is designed ([ADR 0006](docs/decisions/0006-approval-ledger-and-audit-chain.md)) but not built yet.
- **Treats your data as yours.** Accounts are isolated from each other in the database, and you can export or delete everything.

| Job detail: fit and eligibility | Jobs list (dark mode) |
| --- | --- |
| ![Job detail](docs/screenshots/job-detail.png) | ![Jobs in dark mode](docs/screenshots/jobs-dark.png) |

<p align="center"><img src="docs/screenshots/mobile.png" alt="Mobile overview" width="300"></p>

## About the live demo

The [live demo](https://opportunityos-five.vercel.app) is the real React frontend running on sample data. A small in-browser mock (`src/demo/demoFetch.ts`) stands in for the API, so the demo has no server, no real accounts and stores nothing. It is switched on only by the `VITE_DEMO_MODE=1` build flag; normal builds don't include it. The full system (API, worker, database) runs locally with Docker Compose.

## Tech stack

| Layer | Tools |
| --- | --- |
| Frontend | React 19, TypeScript (strict), Vite, Tailwind CSS 4 |
| Backend | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic |
| Data | PostgreSQL 17 with row-level security for per-user isolation |
| Jobs | Separate worker process for ingestion and matching |
| Local infra | Docker Compose: db, migrate, api, worker, mailpit, web |
| CI | GitHub Actions: lint, types, tests, migrations, secret scan (gitleaks), dependency audits |

## Engineering highlights

- **Tests.** About 1,900 backend tests (the last full database run: 1,874 passed) and 189 frontend tests. They cover cross-user isolation, CSRF, session handling, migrations and query plans.
- **Security by default.** HttpOnly `__Host-` session cookies, CSRF tokens held only in memory, and a strict Content Security Policy with no inline scripts or styles (a test enforces it). Every API response and every scraped job description is treated as untrusted, validated, and rendered through a safe content tree, never as raw HTML.
- **Honest UI states.** Each data view has explicit loading, empty, stale, error and partial states, so the app never shows invented numbers.
- **Decisions on record.** Architecture decisions are in [`docs/decisions/`](docs/decisions/) and the security model is in [`docs/SECURITY.md`](docs/SECURITY.md).

## Run it locally

Requires Docker with Compose v2, Node 22 and [uv](https://docs.astral.sh/uv/).

```bash
cp -n .env.example .env          # local-only placeholder values, no real secrets
scripts/dev-up.sh                # build + docker compose up -d --wait
curl -fsS localhost:8000/healthz # API
curl -fsS localhost:8000/readyz  # ok once migrations are at head
```

App: http://localhost:5173 · Mailpit: http://127.0.0.1:8025 · Postgres: 127.0.0.1:55432.
Login and email need local keys first (`gate-key rotate`, `seal-keygen`, a strong `LIMITER_PEPPER`, invites via `create-invite`): see `backend/README.md` and `docs/runbooks/owner-cli.md`. Stop with `docker compose stop`; `docker compose down -v` also deletes the local database.

Frontend only, with demo data:

```bash
npm ci
VITE_DEMO_MODE=1 npm run build && npx vite preview
```

## Checks

```bash
npm run lint && npm run typecheck && npm test && npm run build
npm run test:headers && npm run size
cd backend && uv sync --frozen && uv run ruff check . && uv run mypy && uv run pytest -q
```

Database tests and the CI-equivalent scans are described in `backend/README.md` and `CLAUDE.md`.

## Project status

Personal, local-first MVP ([ADR 0011](docs/decisions/0011-personal-local-first-mvp-rescope.md)). Working now: accounts, profile, job ranking with explanations, eligibility checks, save/dismiss, data export and deletion. Next on the [roadmap](docs/ROADMAP.md):

- live job sources, once each provider's terms are checked
- jobs you add yourself
- an application tracker
- CV upload
- AI-drafted cover letters built only from facts you have confirmed

## Documentation

- Architecture and decisions: `docs/ARCHITECTURE.md`, `docs/decisions/`, `docs/DECISIONS.md`
- Data and security: `docs/DATABASE_SCHEMA.md`, `docs/SECURITY.md`, `docs/DATA_INVENTORY.md`
- Operations: `docs/runbooks/` (local deploy and rollback, migrations, backups, owner CLI, incidents)
- Plan: `docs/ROADMAP.md`, `docs/PROGRESS.md`
