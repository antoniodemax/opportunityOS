# Session handoff

Resume: read CLAUDE.md -> docs/PROGRESS.md ("Phase 1 tasks" table is authoritative) -> `git status` / `git log --oneline`.

State (2026-10-14): Phase 1 in progress, NOT exited. Nothing pushed (main is ahead of origin; push needs B-02). Not production-ready: live job fetching is disabled (D-001), nothing is deployed (B-02), browser E2E is blocked (D-002), and Phases 2-7 (resume/AI, application workspace and approval gate, tech intelligence) have no code.

Done this session (all reviewed by fresh-context agents, review findings fixed, full DB suite 1721 passed / 2 NOT RUN / 1 strict xfail on a quiet DB):
- Migration cleanup: dev DB and fresh-from-head schema dumps identical; 0001-0008 hash-frozen (`tests/migrations/test_migration_freeze.py`). New schema changes = new revisions only.
- T22A owner CLI ops (`python -m app.cli source|job|report|queue|user|deletion ...`, migration 0008). Admin HTTP routes stay disabled until TOTP.
- T25 privacy screen and public `/deletion-status` page.
- T26 API security headers + production-preview header test (CI), R-READ limits.
- T28 local performance baseline (`docs/perf/phase1-local-baseline.md`).
- RG5 review: RG2 and T21 fixes formally re-verified PASS; RG4 slice pass-with-findings (no Critical/High). Exit-criteria table: 3, 5, 8, 10[L], 14 MET; others partial or owner-blocked (see PROGRESS).

In progress when this was written (uncommitted, may be partial): RG5 follow-up fixes (migration 0009: CLI `source status`/`queue list`, `user_set_status` lock, deletion-status global limit, invite-email scrub), security test gaps (log scrub, golden route-policy table, identity gaps), T29 staging prep (`infra/staging/`, `infra/vercel.json.template`, `scripts/staging-preflight*`) and T30 runbooks/BACKUP NOTE. Check `git status`; verify each with its targeted tests and a full suite before committing.

Next tasks in order: finish/verify the in-progress items -> freeze 0009 -> T30 runbooks + BACKUP NOTE + local application rollback rehearsal -> PRD traceability Tests/Status columns for Phase 1 (exit criterion 13) -> full suite on a quiet DB -> P1-T31 owner disposition -> P1-T32 exit (local parts only).

Verify:
- `docker compose up -d --wait db`
- `cd backend && REQUIRE_DB_TESTS=1 TEST_ADMIN_URL=postgresql+psycopg://postgres:localdev@127.0.0.1:55432/postgres uv run --env-file ../.env pytest -q` (run alone: concurrent agents on the shared DB stall it)
- frontend: `npm run typecheck && npm test && npm run build && npm run size && npm run test:headers`; lint via `rtk proxy npx eslint .`

Local demo stack: api/worker/web/mailpit running at http://localhost:5173 (Mailpit http://localhost:8025), DB at 0008, demo invite for demo@example.test, fixture jobs held visible (`ingest-fixtures --release` to undo). The dev secrets used to start it (K_GATE, seal keys, pepper, CSRF secret) lived in the session scratchpad, which is gone: on the next restart regenerate them (`gate-key rotate`, `seal-keygen`, fresh LIMITER_PEPPER/CSRF_HMAC_SECRET; backend/README.md) — existing sessions and invites will then be invalid.

Owner decisions needed (agents must not accept these):
- D-002 / B-10: approve Vitest, Playwright, axe, locust, Lighthouse (unblocks exit criteria 1, 2, 4 XSS/a11y, 9).
- B-02: authorize push / CI on GitHub / staging accounts (criteria 1, [S] parts); B-01, B-04, B-05, B-07, B-08 for staging details.
- D-001 / B-03: read Jobicy's Terms (live ingestion, criterion 7 "working link").
- D-016 sponsorship rule; D-013 SQL-compromise residual; D-014 PyNaCl; D-017 T22A spec deviations.
- New: confirm deferring the T22 admin HTTP routes (dev/test) against PRD FR-ADM-1.4 / FR-AUTH-7.2.
- U-9 audit subject_id residue after deletion; U-7 export/deletion SLAs; D-005 / B-09 DPA assessment and final policy text (also: may a suspended user request deletion?).
- Criterion 12 / P1-T31: owner spot-check of reviews and disposition of open Mediums.

Rules: one shared DB; never `down -v` while agents or the demo stack run. Do not push, create accounts, enable live ingestion, submit applications, commit secrets, or accept owner decisions on the owner's behalf. Do not start Phase 2 until Phase 1 exit is met or remaining blockers are explicitly owner-accepted.
