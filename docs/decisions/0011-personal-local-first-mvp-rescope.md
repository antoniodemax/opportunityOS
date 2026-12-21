# ADR 0011: Rescope to a personal, local-first MVP

Date: 2026-11-06 · Status: Accepted by the owner (D-018, 2026-11-06)
Supersedes: the "future multi-user public SaaS" product scope in `docs/BRIEF.md`, `docs/PRD.md` and the phase ordering of `docs/ROADMAP.md`, in the cases listed below. Does NOT revive `docs/legacy-local-first/` (it stays superseded; this ADR keeps the current architecture).

## Decision
OPPORTUNITY OS is a **personal, local-first job discovery and application management assistant** for its owner. This ADR is the authoritative scope; where older documents conflict with it, this ADR wins.

**Target coverage:** Kenya, East Africa, and global remote opportunities.

**Primary workflow (MVP):** discover genuine opportunities -> filter/search -> match against the user's actual skills and experience -> assess eligibility honestly (location and sponsorship uncertainty stated, never guessed) -> explain matches and qualification gaps -> store a private CV and use only user-confirmed profile facts -> prepare truthful, tailored application materials -> track applications and their progress.

**Unchanged hard rule:** no external submission or sharing of personal information without the user's fresh, explicit, job-specific approval. Until a feature that acts externally exists, the workflow is a hand-off: the app opens the employer or listing page, the user applies, and the user confirms the status.

## What stays (preserved, not re-litigated)
- Architecture and stack: FastAPI modular monolith + worker, Postgres, SQLAlchemy/Alembic, React/TS/Vite/Tailwind (ADR 0002, 0005, 0008, 0009); migrations 0001-0009 stay hash-frozen.
- All completed Phase 1 implementation and its tests.
- Security controls already built are **retained**: session auth and CSRF, per-user isolation (RLS + app scope, ADR 0004), security headers, the input sanitizer and SSRF-safe HTTP, treating retrieved content and model output as untrusted, secrets only via env, audit trail, privacy export/deletion. They may be simplified only with a recorded reason, never removed just because they were designed for SaaS.
- Approval ledger design (ADR 0006) stays the design for any future external action.
- Source compliance rules (FR-SRC, `docs/INTEGRATIONS.md`): every source needs a source card and an owner terms decision before live enabling. Public data is not automatically licensed.

## Deferred (SaaS-only; not MVP work, not deleted)
Public launch and beta (ROADMAP Phases 5-7), staging provisioning (P1-T29 provisioning, ADR 0007, B-01/B-04/B-05/B-07/B-08), production hosting, admin HTTP routes and TOTP (P1-T22, D-012), multi-worker concurrency/locust/Lighthouse load work, Kenya DPA / ODPC registration and DPA assessment (D-005, B-09; revisit before any data of a person other than the owner is processed), export/deletion SLAs (U-7), U-9, D-013 residual acceptance (revisit before any second user), [S] staging evidence in all phase exit criteria.

## Future (after the MVP)
Technology intelligence and briefings (ROADMAP Phase 4; `src/features/briefing/` stays a placeholder), provider submission integrations, additional advanced AI features.

## Consequences
- Phase gating: the personal MVP milestones in `docs/ROADMAP.md` ("Personal MVP (authoritative)") replace the Phase 2/3 entry rule "Phase 1 must be exited first". Phase 1 local criteria that remain open are carried into those milestones; Phase 1 is still NOT marked exited.
- Still open and NOT decided by this ADR: D-001 (Jobicy terms), D-002 (Playwright/Vitest), D-003 (budget / Claude API spend), D-016 (sponsorship), B-02 (push to GitHub). Silence is not acceptance.
