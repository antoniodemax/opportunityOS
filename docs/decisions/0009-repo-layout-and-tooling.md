# ADR 0009: Repository layout and tooling

Date: 2026-10-11 · Status: Accepted (review date 2026-10-11; reviewers: independent fresh-context review agents; owner spot-check pending). Dev-dependency approvals that are still owner decisions are recorded in `docs/DECISIONS.md`. Amended 2026-10-11 (security re-review): PyNaCl added as a runtime dependency (D-014, PROPOSED).
Serves: PRD C-1, C-2, NFR-QA-1 to 5, NFR-SEC-7, NFR-COST-1; ARCHITECTURE section 4.

## Context
The repository already holds a Vite + React 19 + TypeScript + Tailwind 4 frontend at the repo root (`src/`, `package.json`). `backend/`, `infra/` and `scripts/` exist and are empty. The stack direction is fixed by the BRIEF (PRD C-1). One developer; budget $0; every tool must be free and reversible.

## Decision
Single repository, no workspaces tool. Layout:
- `src/`, `public/`, `index.html`, `package.json`, `vite.config.ts`, `tsconfig*.json`, `eslint.config.js`: the existing frontend stays at the repo root (no move, so history and the passing `npm run lint` / `npm run build` baseline are preserved). Feature folders `src/features/{auth,profile,jobs,admin,privacy}`, one API client at `src/api/client.ts`.
- `backend/`: Python project managed by uv (`pyproject.toml`, `uv.lock`, `.python-version`), package `backend/app/<module>/{models,repo,service,schemas,api}.py` mirroring ARCHITECTURE section 4, migrations in `backend/migrations/`, tests in `backend/tests/{unit,integration,security,migrations}/`, committed OpenAPI snapshot `backend/openapi.json`.
- `compose.yaml` (root), `backend/Dockerfile`, `infra/` (Postgres bootstrap and role SQL, hosting notes), `scripts/` (dev and verification scripts, e.g. `verify_jobicy_terms.sh`), `docs/` (specs; ADRs in `docs/decisions/`, owner decisions and authorizations in `docs/DECISIONS.md`, source dossiers in `docs/sources/`, dated research evidence in `docs/research/`).
- ADRs live in `docs/decisions/` (not `docs/adr/`), numbered sequentially, never renumbered; a superseding ADR links the old one.
Tooling (all free OSS, versions pinned by lockfile or exact version, no `@latest`):
- Backend: uv, FastAPI, Pydantic v2 + pydantic-settings, SQLAlchemy 2 (sync) with psycopg 3, Alembic, pwdlib[argon2], PyNaCl (libsodium sealed boxes: the API seals one-time tokens in `send_email` jobs to the worker's public key, DATABASE_SCHEMA 6.1; added by the security re-review N-1; PROPOSED owner approval DECISIONS D-014; free OSS, license and wheel availability to be confirmed when added in P1-T09), httpx; dev: pytest, pytest-cov, hypothesis, ruff (lint and format), mypy `--strict`, import-linter (the import-boundary check in ARCHITECTURE section 4), pip-audit, locust.
- Frontend: existing Vite/React/TS/Tailwind/ESLint; scripts `typecheck`, `test`, `size`, `test:e2e` are added before CI exists (a placeholder must fail loudly with `NOT RUN` and be recorded as an exception, never exit 0). Vitest + Testing Library and Playwright + axe are PROPOSED dev dependencies, owner approval pending; the plan proceeds with Vitest on the assumption it is reversible (fallback `node:test`), recorded as an accepted risk until the owner answers.
- CI: GitHub Actions with pinned action SHAs; gitleaks, actionlint and Lighthouse CI pinned to exact versions; the fake-secret negative test for the secret scanner runs locally or in a fork, never pushed to origin. Dependency audit: `uv export --frozen --no-hashes --no-emit-project` then `pip-audit --no-deps --disable-pip -r <file>`, and `npm audit --audit-level=high`.
- Local: Docker Compose with an explicitly tagged Postgres image (never `latest`), a one-shot `migrate` service whose exit is proven with `docker compose up -d --wait` (with a documented fallback), Mailpit for dev email.

## Consequences
- The frontend keeps the repo root, so frontend and backend tooling live side by side; root `package.json` scripts must not assume a `frontend/` directory.
- Backend tests run against real Postgres in Docker; there is no local Postgres server on the development machine.
- Tool choices are reversible; the ones that need an owner decision are adding Vitest/Playwright (DECISIONS D-002) and the runtime dependency PyNaCl (DECISIONS D-014).
- Docker Hub anonymous pull limits can block CI; such a failure is reported as BLOCKED, not FAIL.

## Alternatives rejected
- Moving the frontend to `frontend/`: churn with no benefit now. Revisit if a second JS package appears.
- A monorepo build tool (Nx, Turborepo): unnecessary for two packages.
- Poetry or pip-tools instead of uv: uv is installed and locks reproducibly.
