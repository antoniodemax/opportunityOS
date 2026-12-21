# Session handoff

Resume: read CLAUDE.md -> docs/PROGRESS.md (task table and "Phase 1 exit status" are authoritative) -> `git status` / `git log --oneline`.

State (2026-10-14): Phase 1 in progress, NOT exited. Nothing pushed (main is ahead of origin; push needs B-02). Not production-ready and not fully functional: live job fetching is disabled (D-001), nothing is deployed (staging prepared only, B-01/B-02), browser E2E is blocked (D-002), admin HTTP routes are disabled until TOTP, and Phases 2-7 (resume/AI, application workspace and approval gate, tech intelligence) have no code. Phase 2 must not start until the Phase 1 exit is met or the remaining blockers are owner-accepted.

Last verified (quiet DB, no agents): backend full DB suite 1874 passed / 2 NOT RUN / 1 strict xfail; frontend 189/189, headers 5/5, staging 32/32; gitleaks/pip-audit/npm audit clean; live API smoke passed. Migrations 0001-0009 hash-frozen (new schema changes = new revisions only).

Possibly in progress (uncommitted) when this was written: T28 unfiltered-count fix + multi-worker concurrency measurement (`docs/perf/phase1-local-baseline.md`), PRD status sync. Check `git status`; verify with targeted tests and a full suite before committing.

RESCOPE (2026-11-06, owner-approved, ADR 0011 / D-018; supersedes the "Phase 2 must not start" and "Next tasks" lines above where they conflict): personal local-first MVP, coverage Kenya / East Africa / global remote. Follow `docs/ROADMAP.md` "Personal MVP (authoritative)" milestones M0-M6. Deferred SaaS items in the decision list below (B-01, B-04, B-05, B-07, B-08, B-09, D-005, D-013, U-7, U-9, T22 admin routes, staging) are NOT current work. Audit 2026-11-06: Jobicy disabled/pending in the live DB, the fixture hold is released, so the jobs screen is empty. T28 diff is unverified (see PROGRESS "Personal MVP rescope").

Next tasks: M0 verified 2026-12-21 (xfail restored; targeted tests 15 passed / 1 strict xfail; awaiting owner-approved commit) -> M2a user-entered jobs and M3 application tracker (no owner decision needed) -> M1 once the owner records D-001.

Verify:
- `docker compose up -d --wait db`
- `cd backend && REQUIRE_DB_TESTS=1 TEST_ADMIN_URL=postgresql+psycopg://postgres:localdev@127.0.0.1:55432/postgres uv run --env-file ../.env pytest -q` (run alone; concurrent agents on the shared DB stall it; about 11 min)
- frontend: `npm run typecheck && npm test && npm run build && npm run size && npm run test:headers && npm run test:staging`; lint via `rtk proxy npx eslint .`

Local demo stack: http://localhost:5173 (Mailpit http://localhost:8025), DB at 0009, fixture jobs held visible (`python -m app.cli ingest-fixtures --release` to undo). Dev secrets live OUTSIDE the repo in `~/.config/opportunity-os/dev-secrets.env` (mode 600). Start/restart with:
`docker compose --env-file .env --env-file ~/.config/opportunity-os/dev-secrets.env up -d --wait`
Owner CLI on the host: `cd backend && set -a && . ../.env && . ~/.config/opportunity-os/dev-secrets.env && set +a && unset DATABASE_URL && APP_ENV=development MIGRATOR_DATABASE_URL=postgresql+psycopg://app_migrator:$APP_MIGRATOR_DB_PASSWORD@127.0.0.1:55432/opportunity uv run python -m app.cli <command>` (see docs/runbooks/owner-cli.md). Existing demo account: demo@example.test (owner's password). Unused invite for demo2@example.test was issued 2026-10-14 (7 days).

Owner decisions needed (agents must not accept these):
- D-002 / B-10: approve Vitest, Playwright, axe, locust, Lighthouse (exit criteria 1, 2, 4 XSS/a11y, 9).
- B-02: authorize push / GitHub CI / staging accounts (criterion 1 and all [S] parts); B-01 host choice, B-04 SMTP (or accept EMAIL_ADAPTER=disabled for staging), B-05 pooler, B-07, B-08 edge.
- D-001 / B-03: read Jobicy's Terms (live ingestion, criterion 7 "working link").
- D-016 sponsorship rule; D-013 SQL-compromise residual; D-014 PyNaCl; D-017 T22A/RG5 spec deviations (incl. owner CLI APP_ENV rule).
- Confirm deferring T22 admin HTTP routes (dev/test) against PRD FR-ADM-1.4 / FR-AUTH-7.2.
- Behaviours locked in by tests, confirm or change: company filter is exact case-insensitive match; include_closed still hides expired jobs; free text refuses zero-width joiner (breaks some emoji).
- U-9 audit subject_id residue after deletion; U-7 export/deletion SLAs; D-005 / B-09 DPA assessment and final policy text; may a suspended user request deletion?
- Criterion 12 / P1-T31: owner spot-check of the reviews and disposition of open items.

Rules: one shared DB; never `down -v` while agents or the demo stack run. Do not push, create accounts, enable live ingestion, submit applications, commit secrets, or accept owner decisions on the owner's behalf.

PORTFOLIO DEMO (2026-12-21, owner-requested): frontend-only demo deployed to Vercel at https://opportunityos-five.vercel.app (project `opportunityos`, account antoniodemax). Build flag `VITE_DEMO_MODE=1` (vercel.json buildCommand) sets `__DEMO__`, which swaps the API client's fetch for the in-browser mock `src/demo/demoFetch.ts` (sample jobs, no backend, nothing stored) and shows a demo banner. Normal builds fold `__DEMO__` to false and tree-shake the mock out (verified: sample strings absent from the normal bundle). Verified: typecheck, eslint, 189/189 unit, headers 5/5, size 106.67 kB gzip, mock responses decode with the real decoders, live `/` and `/jobs` 200 with production CSP. Redeploy: `vercel deploy --prod --yes`. Upload is allowlisted by `.vercelignore`. Repo not pushed (B-02); the banner links to the GitHub repo.
