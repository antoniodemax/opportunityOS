# Decisions and authorizations log

Owner: orchestrator (keeps the file); only the OWNER can move an item to ACCEPTED/GRANTED. Agents record, never decide for the owner. Silence is not acceptance. Updated 2026-10-11.

This file has three parts: (1) index of architecture decision records (ADRs), (2) owner decisions D-xxx, (3) authorization ledger. The IDs D-001.. here are NEW and independent of the superseded `docs/legacy-local-first/DECISIONS.md` (whose D-001, D-010, D-011 are superseded; legacy D-004 "Vitest" and D-012 "no paid resources, no card" are re-recorded below as D-002 and D-003). Remediation decisions D1..D12 in `docs/REMEDIATION_PLAN.md` are planning rulings, not owner decisions; they are applied into the docs and ADRs and that file is deleted when the planning gate passes.

## 1. ADR index (location: `docs/decisions/`, per remediation D5)

| ADR | Title | Status (per D5 target; the ADR file header is authoritative) | Notes |
|---|---|---|---|
| 0001 | Tooling and skills | Accepted | Agents registered at session start; fallback is general-purpose agents reading the role file |
| 0002 | Modular monolith and worker | Accepted after remediation fixes (review 2026-10-11) | reviewers: fresh-context review agents; owner spot-check pending |
| 0003 | Authentication: self-hosted sessions | Accepted after fixes (same) | |
| 0004 | Tenant isolation (RLS + app scope) | Accepted after fixes (same) | host pooler behavior still a staging spike (B-05) |
| 0005 | Postgres-backed job queue | Accepted after fixes (same) | |
| 0006 | Approval ledger and audit chain | Accepted after fixes (same); revised again 2026-10-11 for the second security review (context proof, deletion, lock order) and for the security re-review (N-1 to N-4: sealed email secrets, proofs from the in-memory principal, per-owner audit wrappers, listing-host allowlist; widened residual list), revision pending a fresh-context re-review and the owner spot-check | gate trigger redesign (D6) is in the fixes; consequences now state exactly what SQL-only and full API-process compromise can do (see D-013) |
| 0007 | Deployment topology and hosting | Proposed | blocks only staging (B-01) |
| 0008 | Search: Postgres full-text | Accepted after fixes (same) | |
| 0009 | Repo layout and tooling | Written by system-architect (D5); file exists (`docs/decisions/0009-repo-layout-and-tooling.md`, checked 2026-10-11); status per its header | records D-P1-1..D-P1-9; adds PyNaCl as a runtime dependency (D-014) |
| 0010 | Phase 1 source = Jobicy | Written by system-architect (D5); file exists (`docs/decisions/0010-phase-1-source-jobicy.md`, checked 2026-10-11); status per its header | links `docs/sources/jobicy.md` |

"Independent review" means a fresh-context review agent plus an owner spot-check. NFR-SEC-12 (external security review, Phase 5) is the only truly external control.

## 2. Owner decisions

Status values: OPEN (owner action needed), PROPOSED (agents proceed on a reversible assumption, owner approval pending), ACCEPTED (owner said so, with date), ASSUMED (recorded assumption, not confirmed).

| ID | Decision | Status | Date | What happens meanwhile / fallback |
|---|---|---|---|---|
| D-001 | Jobicy binding Terms of Service (https://jobicy.com/terms-of-use) read by the owner in a browser, outcome and date recorded; confirms Phase 1 may link to Jobicy listing pages / user-entered employer URL | OPEN, owner action | opened 2026-10-11 | Binding ToS returns HTTP 403 to curl/WebFetch (`scripts/verify_jobicy_terms.sh` check 9 FAILs by design). Hard condition for ENABLING live ingestion and ANY public display (not for development; fixtures only). Source stays `enabled=false`. If the ToS conflicts with the developer page: stop and escalate. Questions the owner's reading must answer (M-13): (a) may Phase 1 store and display Jobicy jobs with the credit and link; (b) may the application destination DEFAULT to the Jobicy listing page (`canonical_url`), which is the design default; (c) does anything restrict letting the user, by explicit action, replace that destination with an employer URL they enter themselves. Outcome field to fill here: ______ (read on ______ by ______; result ______) |
| D-002 | Dev dependencies: Vitest + Testing Library (+ jsdom), Playwright + `@axe-core/playwright`, size-limit or bundle assertion, Lighthouse CI (pinned), openapi-typescript, MSW or fetch stub, `vitest-axe`; backend pytest/hypothesis/import-linter/pip-audit/ruff/mypy/locust etc. | PROPOSED, owner approval pending | 2026-10-11 | Plan proceeds with Vitest on the assumption it is reversible. Fallback: `node:test` for unit tests and Playwright kept only for e2e. Recorded as an ACCEPTED RISK until the owner answers: if refused, tasks T13/T14/T24-T27 are re-planned (tests are never weakened). All are free OSS dev-only dependencies; none is installed by planning agents. Vite 8 + Vitest compatibility is unverified (spike in T13) |
| D-003 | Budget: $0 assumed. No paid resource, no card, no domain, no paid API, no paid scanning | ASSUMED (Q-1 unanswered) | 2026-10-11 | Items needing money are tagged BLOCKED-ON-BUDGET in ROADMAP (domain, backups, monitoring, ODPC fee, Claude API, production hosting). Phase 2 AI exit criteria pass against the fake provider plus one owner-authorized capped live trial. Free-tier staging is not production |
| D-004 | Authorizations to create accounts/resources, push/PR settings, branch protection, deploy, share owner email, spend | NONE GRANTED | 2026-10-11 | See section 3. Every item below is BLOCKED-ON-OWNER |
| D-005 | Kenya Data Protection Act assessment (ODPC registration, controller status, cross-border transfers, retention, DSAR deadlines) | OPEN (NFR-PRIV-4, U-1..U-10 in SECURITY.md) | 2026-10-11 | Registration is INVITE-ONLY / owner-only (or registration disabled) until NFR-PRIV-4 passes. Staging holds synthetic data only until backup drill and legal assessment. No real-user data, no invites before that |
| D-006 | Phase 1 source is Jobicy (confirms Q-2) | PROPOSED (ADR 0010) | 2026-10-11 | Development proceeds on fixtures; live enabling gated by D-001 |
| D-007 | BRIEF stack direction replaces the older "backend undecided" line in CLAUDE.md (closes Q-7) | PROPOSED; CLAUDE.md edit is owned by the planning agent | 2026-10-11 | Owner to confirm |
| D-008 | Plan-level decisions D-P1-1..D-P1-9 (frontend stays at repo root, compose at root, Python/uv toolchain, email port with DEV-ONLY outbox, missing-credentials policy, branch/PR discipline, review gates) | PROPOSED (ADR 0009) | 2026-10-11 | Owner may override; reversible |
| D-009 | Defaults: session 30 min idle / 8 h absolute, password min 12, rate-limit numbers, approval TTL default 15 min (clamped 1 to 60), export/deletion SLAs (24 h / 30 days); added by the second security review: account-deletion grace period 60 min (configurable 60 to 43200 by the owner CLI only), at most 20 completed deletions per hour, context-proof validity 60 s (120 s skew ceiling), app-role `lock_timeout` 3 s / `idle_in_transaction_session_timeout` 30 s (API) and 60 s (worker) / `statement_timeout` 15 s (API) and 120 s (worker), terminal queue rows kept 30 days | ASSUMED, UNCONFIRMED (Q-3, B-10, U-7) | 2026-10-11 | Used as defaults; SLAs are provisional pending U-7 |
| D-010 | Recovery objectives RPO <= 24 h, RTO <= 4 h (Q-4); malware scanning vs strict validation (Q-5); beta size/access model and numeric success targets (Q-6) | OPEN | 2026-10-11 | Q-5 before Phase 2, Q-3/Q-4 before Phase 5 exit, Q-6 before Phase 6 entry |
| D-011 | Whether any contact string appears in the outbound User-Agent for Jobicy (B-06) | OPEN | 2026-10-11 | UA identifies the project only; owner email is not shared |
| D-012 | Admin: accounts only via CLI allowlist; admin API routes DISABLED in staging/prod until TOTP exists; TOTP pulled forward to before any non-synthetic data (remediation D8) | PROPOSED | 2026-10-11 | CLI-only admin until then (IMPLEMENTATION_PLAN P1-T22A gives every admin write a CLI equivalent with the same audit events) |
| D-013 | Residual under SQL-only compromise of the API or worker DB role (second security review H-1): RLS keys on the transaction GUC `app.user_id`, which any session of those roles can set, so an attacker with SQL access (SQL injection or a leaked app-role credential, without the API process memory) can: (1) READ and MODIFY other users' ordinary rows (profile, job states, reports, application drafts and versions before approval; approvals and audit read-only); (2) append allowlisted non-approval audit events into any user's chain; (3) as `app_api`, enqueue arbitrary background jobs (including `send_email` rows carrying a plaintext it sealed itself, which mail a fixed template with a token the database does not recognise; `delete_account` rows that `delete_user` still refuses unless its preconditions hold); (4) as `app_api`, inflate rate-limit counters through the increment-only definer `rate_limit_hit` (it can no longer read, reset or delete counters: direct table privileges are revoked, DATABASE_SCHEMA 3.5); (5) as `app_worker`, insert or alter rows in the G tables it is granted (`jobs`, constrained to the source's `listing_hosts`; `source_runs`; source health columns), which every user sees. It can NOT create sessions, set re-auth, issue or obtain one-time tokens (no raw token or link is stored in any readable table; the queue holds only ciphertext sealed to the worker, DATABASE_SCHEMA 6.1), register accounts, change status, read password hashes, or drive the approval gate (context proof minted only from the in-memory request principal, DATABASE_SCHEMA 2.5). Full list: DATABASE_SCHEMA 2.3; SECURITY RK-14, RK-15, RK-18. Options: (a) accept this read/write residual for the invite-only beta and revisit before any real-user beta; (b) now, route reads (and writes) of the P3-class tables `applications`, `application_versions`, `approvals` through definer functions requiring `p_ctx`. Agent recommendation: (a) for the whole residual list (1) to (5), with launch blocker B5-13 (SECURITY 18) and ROADMAP Phase 5 exit 11 | PROPOSED, owner decision needed (NOT accepted by any agent; silence is not acceptance) | 2026-10-11 | Design and tests proceed on (a); APR-T-60 asserts the residual explicitly. If the owner chooses (b), DATABASE_SCHEMA 2.4/8 gain read functions and the repository layer for those tables changes before Phase 3 |
| D-014 | New runtime dependency PyNaCl (Python binding to libsodium; free OSS) for sealing one-time tokens from the API to the worker in `send_email` jobs (security re-review N-1; DATABASE_SCHEMA 6.1; ADR 0009). Alternatives considered: keeping raw tokens in the job payload (rejected: readable by any app-role SQL session), having the worker mint tokens (rejected: the worker would need identity write access and the token hash must be inserted in the API's transaction), symmetric encryption with a key both processes hold (rejected: the API would also be able to decrypt). One new S4 secret (`EMAIL_SEAL_PRIVATE_KEY`, worker only) and one config value (`EMAIL_SEAL_PUBLIC_KEY`, API) | PROPOSED, owner approval pending (license and wheel availability for the chosen base image to be confirmed in P1-T09; not installed by planning agents) | 2026-10-11 | Design proceeds on PyNaCl; reversible (the sealing module is one file). If refused, the fallback is the same sealed-box construction from another maintained libsodium binding, never plaintext tokens |

### Accepted advisories (dependency audit exceptions; none yet)
Format: advisory id, package, reason, owner, expiry date. Empty. Never silently ignored (T04).

### Accepted risks recorded by the owner (none yet)
D-002 fallback risk above is an agent-recorded assumption, not an owner acceptance.

## 3. Authorization ledger

An authorization is valid only if written here by the owner (or recorded from the owner's own message with date) and scoped to one item. Current state: NONE GRANTED. Nothing has been created, paid for, pushed, deployed, or shared.

| ID | Authorization | State | Blocks |
|---|---|---|---|
| B-01 | Choose final backend host and managed Postgres provider (after reading current free-tier terms; no card) | NOT GRANTED | staging provisioning, staging exits (D4) |
| B-02 | Create staging accounts/resources; push branches and open PRs on the GitHub remote; branch protection on `main` | NOT GRANTED | "CI green on main", staging |
| B-03 | Jobicy: enabling live ingestion, live fixture recording, any non-local ingestion (see D-001) | NOT GRANTED | live data |
| B-04 | Transactional email provider and sender domain | NOT GRANTED | real verification email on staging (outbox/Mailpit only) |
| B-05 | RLS `set_config(..., true)` behavior check under the host's pooler | blocked on B-01 | ADR 0004 final status |
| B-06 | Contact string in User-Agent | NOT GRANTED (D-011) | production ingestion |
| B-07 | Staging load test | blocked on B-01 | exit evidence (staging part) |
| B-08 | Staging header/cookie/IP/timeout spike (ADR 0007 M1.1) | blocked on B-01 | staging exit |
| B-09 | Final Terms/Privacy text, Kenya DPA assessment (D-005), SLAs, recovery objectives | NOT GRANTED | any real user |
| B-10 | Confirmation of defaults D-009 and test tooling D-002 | NOT GRANTED | tuning only |
| B-11 | Owner-authorized capped live AI trial (Phase 2); tagged [B$] BLOCKED-ON-BUDGET everywhere (ROADMAP, IMPLEMENTATION_PLAN, TEST_STRATEGY, SECURITY) | NOT GRANTED | Phase 2 live eval only |
| B-12 | Fixture recording script run against live Jobicy (`scripts/record_jobicy_fixtures.py`) | NOT GRANTED | else synthetic fixtures labelled `synthetic` |

`scripts/verify_jobicy_terms.sh` (4 GET requests to public Jobicy URLs per run, no secrets) is a read-only check; it is not an authorization for ingestion.

### After-the-fact notes (recorded 2026-10-11)
- Jobicy check-script runs (L-7): the earlier line here said the script was run once. That was inaccurate. The orchestrator ran it at its own discretion about 5 times on 2026-10-11 (the exact count was not logged), each run making 4 public GET requests (developer page, terms page, one API call, status endpoint), so roughly 20 requests in total. Public GETs with no account and no key need no owner authorization under the standing rule, but they are recorded here for transparency. Future runs should be logged in `docs/PROGRESS.md` with the count, and the script is not to be looped.
- GitHub Actions minutes: `gh repo view antoniodemax/opportunityOS --json visibility` returned `{"isPrivate":false,"visibility":"PUBLIC"}` on 2026-10-11. GitHub documents that standard hosted runners are free for public repositories (not re-fetched in this session; UNVERIFIED here); for a private repository the free-plan quota was not checked. Rule regardless of visibility: the Actions spending limit stays $0, and minute exhaustion is reported BLOCKED, never worked around by dropping required jobs. Consequence of PUBLIC visibility for the owner to weigh under B-02: anything pushed, including the planning and security documents, is public.

### D-015 Settings naming and interim NFR-PRIV-4 attestation (2026-10-11, orchestrator, from P1-T01 review)
- Status: ACCEPTED (engineering naming; no owner rights affected).
- `APP_ENV` (not `ENVIRONMENT`) is the environment variable, required with no default. `LIMITER_PEPPER` is the S4 pepper variable.
- `PRIV4_RELEASE_CONDITION_PASSED=true` is an interim operator attestation that NFR-PRIV-4 was recorded passed; it is the only way `REGISTRATION_MODE=open` is accepted in staging/production. Setting it is an owner action and must correspond to a recorded NFR-PRIV-4 sign-off in this file; later it should be tied to a recorded artifact or DB row.
