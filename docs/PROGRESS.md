# Progress

**Current phase:** 1 (secure job-discovery vertical slice), IN PROGRESS. Phase 0 planning gate PASSED 2026-10-11.
**Date:** 2026-10-11

## Phase 0 closure (P1-T00)
- Planning docs written: PRD, ROADMAP, INTEGRATIONS, ARCHITECTURE, DATABASE_SCHEMA, API_SPEC, SECURITY, TEST_STRATEGY, IMPLEMENTATION_PLAN, ADRs 0001-0010, DECISIONS, DATA_INVENTORY, sources/jobicy.md, research/*.
- Independent reviews (fresh-context agents; "independent" = separate fresh-context agent + owner spot-check, which is still pending): (1) consistency, (2) security, (3) feasibility/compliance -> remediation D1-D12; (4) fresh security verification -> blocked on H-1 (forgeable identity under SQL compromise of app_api) and H-2 (free-target destructive definers) -> fixed (identity definers, HMAC context proof, request-derived delete_user); (5) re-review -> blocked on N-1 (raw tokens to worker) and N-2 (proof minting source) -> fixed (sealed-box email secrets, in-memory principal); (6) final re-review: VERDICT PASS, no unresolved Critical/High.
- Mechanical checks (scripted): requirement IDs, PRD traceability Design/Test coverage (110/110), endpoint IDs, section anchors, ADR numbers, APR-T/SEC IDs, B-xx IDs all resolve (see review 6 notes; false positives documented).
- `docs/REMEDIATION_PLAN.md` deleted (its decisions now live in the docs/ADRs); remaining mentions of it in docs are historical.
- Medium findings from review 6 (M-1 recipient lookup definer, M-2 session_touch ordering, M-3 worker queue tampering residual, M-4 RK-7/RK-17 owner surfacing, plus lows) are being fixed in docs; MUST land before P1-T09/T10.
- Owner spot-check of ADRs 0002-0006/0008 and owner decisions remain OPEN (see DECISIONS.md); silence is not acceptance.

## Phase 1 tasks
| Task | Status | Evidence |
|---|---|---|
| P1-T01 backend skeleton | DONE (reviewed RG1: accept after fixes, re-verified) | `cd backend && uv run ruff check . && uv run mypy app && uv run pytest -q --cov=app --cov-fail-under=80` -> 208 passed, 98.64% coverage (run by orchestrator 2026-10-11); staging start without secrets rc=1; unset APP_ENV rc=1. Doc follow-ups applied (APP_ENV naming, LIMITER_PEPPER, D-015, METHOD_NOT_ALLOWED, EP-META-01 body, OpenAPI local-only). |
| P1-T03A frontend scripts | DONE (verified by orchestrator) | lint/typecheck/test/build/size exit 0; size 68.54 kB gzip / 200 kB; test:e2e exits 1 NOT RUN (placeholder, D-002). Not yet independently reviewed (low risk; include in RG review of T04). |
| P1-T02 Compose + Postgres | NEXT | |

## Verified environment
Linux, Claude Code 2.1.294, Node 22.22.2, npm 10.9.7, Python 3.12.3, uv 0.12.3, Docker 29.1.3 + Compose 2.40.3, gh authenticated. Repo `antoniodemax/opportunityOS` is PUBLIC: any push publishes all docs (push requires owner authorization B-02).
Agents: 11 files in `.claude/agents/` load via `claude -p --agent <name>`; not invocable by name in the session that created them (general-purpose agents read the role file instead).

## Known issues / blockers
- No push / staging / accounts authorized (B-01, B-02, B-04). Jobicy Terms unread (D-001, B-03): live ingestion disabled.
- D-002 (Vitest/Playwright) PROPOSED: frontend component/E2E tests BLOCKED. D-013 (SQL-compromise residual) and D-014 (PyNaCl) PROPOSED for owner.
- Kenya DPA items U-1..U-15 UNRESOLVED; registration invite-only, staging synthetic data only.
- Starlette testclient httpx deprecation warning (harmless now).
- Fluent software factory not found (ADR 0001). Duplicate plugin installs.

## Next task
P1-T02 (Docker Compose with Postgres, Dockerfile, env wiring) per docs/IMPLEMENTATION_PLAN.md, after it the T03 migrations/role bootstrap. Must include Postgres logging settings from review 6 (log_parameter_max_length=0 etc.) once the docs agent lands them.

## T03A evidence (P1-T03A, 2026-10-11)
- Scripts added to `package.json`: `typecheck` = `tsc -b`; `test` = `node --test "src/**/*.test.ts"` (node:test FALLBACK); `size` = `node scripts/check-bundle-size.mjs` (stdlib, gzip of initial JS from `dist/index.html`, budget 200 kB, `BUNDLE_BUDGET_KB` override); `test:e2e` = `node scripts/not-run.mjs Playwright`. No packages installed; `package-lock.json` unchanged.
- Choice recorded: Vitest is NOT installed because D-002 is still PROPOSED with no owner approval (B-10 NOT GRANTED). The plan's stated fallback (`node:test`) is used with one real test, `src/sanity.test.ts` (2 tests). Because node cannot import `App.tsx` (asset/JSX imports), the test asserts on module source (default export of `App`, `main.tsx` renders it); it is weaker than the plan's "app module exports" check and is replaced by a real component test when Vitest is approved (T13).
- EXCEPTION 1: `npm run test:e2e` is a PLACEHOLDER; prints `NOT RUN: Playwright not approved/installed (DECISIONS.md D-002)` and exits 1. Unblocker: owner approves D-002 (Playwright + axe), config arrives in T26/T27. CI job must report BLOCKED.
- Unit tests are real (not an exception) but run under `node:test`; component/DOM/a11y tests remain BLOCKED until Vitest + Testing Library are approved.
- Results: `npm ci` ok; `npm run lint` 0; `npm run typecheck` 0; `npm test -- --run` 0 (2 pass); negative control (renamed the default export) made `npm test` exit 1, restored to 0; `npm run build` 0; `npm run size` 0 (68.54 kB gzip of 200 kB); `npm run test:e2e` exit 1 with NOT RUN message; `npm audit --audit-level=high` 0 (0 vulnerabilities).
