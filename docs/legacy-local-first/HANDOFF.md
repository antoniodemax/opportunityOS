# Handoff

## Current state
Planning docs complete (docs/*.md). Repo still the Vite + React 19 + TS + Tailwind 4 template. `backend/`, `infra/`, `scripts/`, `docs/decisions/`, `docs/research/` are empty. No git repo detected (`.git` exists in listing but tooling reported not a git repository; check).

## Exact next steps
1. Owner answers open questions in docs/DECISIONS.md (at least Q2, Q3, Q4, Q5 for Phase 1).
2. Run independent review of the docs (reviewer agent; security agent on SECURITY_PLAN.md).
3. With owner OK on D-004, begin Phase 1 per docs/IMPLEMENTATION_PLAN.md: start with domain types + approval gate + its unit tests (test first), then Repository, then UI.
4. After each step: `npm run lint`, `npm run build`, tests; record real output in PROGRESS.md.
5. Before Phase 3: read Fuzu ToS, Adzuna country list, ODPC statute text; owner decides D-005/D-006.

## Do not
Submit/send anything externally, install packages without OK, spend money, create accounts, deploy to production.
