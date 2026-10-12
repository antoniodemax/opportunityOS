# Session handoff

Resume: read CLAUDE.md -> docs/PROGRESS.md ("Phase 1 tasks" table is authoritative) -> `git status` / `git log --oneline`.

State (2026-10-12): Phase 1 in progress, NOT exited. A working, reviewed local vertical slice exists: invite-only registration, email verification, login/sessions/CSRF, profile, synthetic Jobicy ingestion, jobs search/save/dismiss/report, deterministic matching with separate eligibility, and the matching UI. Proven live via the Vite proxy and headless Chrome (see PROGRESS "Live smoke evidence").

Next tasks in order: T21 privacy export/delete -> T22/T22A admin API + CLI ops -> T25 screens -> T26 hardening tests (incl. deployed CSP parity) -> T28 perf -> T29 staging config (prepared only) -> T30 docs -> T31 RG5 -> T32 exit. Before any deployment: move the 0003 in-place edit into a new migration.

Verify:
- `docker compose up -d --wait db`
- `cd backend && REQUIRE_DB_TESTS=1 TEST_ADMIN_URL=postgresql+psycopg://postgres:localdev@127.0.0.1:55432/postgres uv run --env-file ../.env pytest -q` (last: 1568 passed, 1 NOT RUN)
- frontend: `npm run typecheck && npm test && npm run build && npm run size`; lint via `rtk proxy npx eslint .` (the RTK hook can misreport exit 2)
Local demo: see backend/README.md; `gate-key rotate`, `seal-keygen`, `create-invite`, then `python -m app.cli ingest-fixtures --hold` (release with `--release`).

Owner decisions pending: D-001 (read Jobicy ToS; live ingestion disabled), D-002 (Vitest/Playwright), D-013 (SQL-compromise residual), D-014 (PyNaCl, implemented pending acceptance), D-016 (sponsorship not_applicable rule), B-02 push/staging authorization, Kenya DPA items (registration invite-only, synthetic data only).

Rules: one shared DB; never `down -v` while agents run. Do not push, create accounts, enable live ingestion, submit applications, commit secrets, or accept owner decisions on the owner's behalf.
