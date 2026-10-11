# Session handoff

Resume: read CLAUDE.md -> docs/PROGRESS.md -> `git status` and `git log --oneline` -> docs/IMPLEMENTATION_PLAN.md (next task in PROGRESS "Next task").

State (2026-10-11): Phase 0 gate PASSED after six review rounds. Phase 1 in progress: P1-T01 (backend/) and P1-T03A (frontend scripts) DONE and verified. Next: P1-T02 Compose + Postgres.

Verify quickly: `cd backend && uv run pytest -q` (expect 208 passed); `npm run lint && npm run typecheck && npm test && npm run build`.

Delegation: project agents in .claude/agents/ may be invocable by name in a NEW session (verify with one call); otherwise use general-purpose agents told to read the role file.

Do not: push (repo is public), create accounts or paid resources, enable live Jobicy ingestion, submit applications, commit secrets, or mark owner decisions as accepted.
