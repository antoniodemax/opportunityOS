# Session handoff

Resume: read CLAUDE.md -> docs/PROGRESS.md -> `git status` / `git log --oneline` -> docs/IMPLEMENTATION_PLAN.md.

State (2026-10-12): Phase 0 gate passed. Phase 1 done and committed: T01, T02, T03, T03A, T04 (CI local-only; GitHub run needs push authorization B-02), T05 RG1 PASS, T06 spike, T07 audit/queue/worker (+follow-ups d17552f), T13 frontend foundation (accepted).
In flight (uncommitted until verified): T08 tenancy framework (owns Docker + backend core); T15/T16 Jobicy adapter, safe_http and sanitizer, DB-free (backend/app/sources, tests/unit/sources); T20 matching pure module (backend/app/matching, tests/unit/matching).

Time-boxed plan (owner gave ~6 h on 2026-10-12): T08 -> T09+T10 identity -> T12 profile -> T15/T17 DB parts + ingestion -> T19 jobs API -> T14 + T24 screens -> one combined review gate (RG2-RG4 scope) -> fixes -> PROGRESS. Deferred if time runs out: T21, T22/T22A, T25-T32 (record as NOT DONE, not skipped silently).

Verify: `docker compose up -d --wait db; cd backend; REQUIRE_DB_TESTS=1 TEST_ADMIN_URL=postgresql+psycopg://postgres:localdev@127.0.0.1:55432/postgres uv run --env-file ../.env pytest -q` (last: 751 passed, 1 NOT RUN); frontend `npm run lint && npm run typecheck && npm test && npm run build`. Note: the RTK hook can report exit 2 for clean ESLint output; run `rtk proxy npx eslint .` to confirm.

Rules: one agent uses Docker at a time. Do not push, create accounts, enable live Jobicy ingestion (D-001), submit applications, commit secrets, or accept owner decisions (D-001, D-002, D-013, D-014 pending).
