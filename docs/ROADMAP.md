# Roadmap: Opportunity OS

Status: draft v0.5 (2026-11-06: personal MVP rescope, ADR 0011 / D-018; v0.4 2026-10-11 planning-gate remediation D1-D12 applied; second security review: Phase 1 exit 4, Phase 3 exits 3 and 6, Phase 5 exit 11). Requirements and IDs: `docs/PRD.md`. Scope source: ADR 0011 (authoritative), then `docs/BRIEF.md`.

## Personal MVP (authoritative, owner-approved 2026-11-06)

This section replaces the phase ordering below for current work. Coverage: Kenya, East Africa, global remote. Each milestone ends with targeted tests run and seen, review of security-relevant code, and a short PROGRESS/HANDOFF update. Nothing here is done yet unless PROGRESS says so with evidence.

**Required for the MVP (in order)**
| # | Milestone | Done when (verification) | Depends on |
|---|---|---|---|
| M0 | Settle the uncommitted T28 work (unfiltered-count test: restore the strict xfail or fix `count_filtered`) and commit | Targeted pytest on `tests/integration/perf/test_query_plans.py` and `tests/integration/jobs/test_jobs_filters_visibility.py` passes; owner approves the commit | none |
| M1 | First real jobs from Jobicy (global remote) | Owner records D-001; owner enables via the CLI; one live pass stores rows; jobs visible in the UI with attribution and working link | D-001 |
| M2 | Kenya / East Africa coverage: (a) user-entered jobs (paste a job found elsewhere: title, company, URL, description, location) through the same normalize/match path; (b) research of compliant Kenya/East Africa/remote sources, one source card each in `docs/sources/` | (a) API + UI tests, cross-user test, entered job gets a match explanation; (b) source cards with terms evidence; each source enabled only after an owner decision | M0 |
| M3 | Application tracker: statuses + history per job, hand-off link, user-confirmed "applied" (no submission) | Backend tests incl. cross-user isolation; UI shows status history | M0 |
| M4 | Private CV storage (upload, strict type/size validation, per-user, exportable/deletable) and user-confirmed profile facts | Upload security tests (type, size, path, isolation); export/deletion cover it | M3 |
| M5 | Eligibility and gap explanation for Kenya/East Africa/remote (location restrictions, sponsorship available/unavailable/unknown/unstated with evidence) | Deterministic tests on fixtures; never shows "eligible" on missing data | M4, D-016 |
| M6 | Truthful tailored drafts (cover letter / CV emphasis) from confirmed facts + job description, unsupported claims flagged; provider abstraction with fake provider in tests | Tests against the fake provider; prompt-injection tests on job text; owner reviews sample drafts; live API only within an owner-set cap | M4, M5, D-003 |

**Approval gate:** no MVP milestone submits or shares anything externally. If any later feature does, ADR 0006 / SECURITY section 13 apply in full before it ships.

**Deferred (SaaS-only, kept for later, see ADR 0011):** Phase 1 [S] items and staging (P1-T29 provisioning), P1-T22 admin HTTP routes/TOTP, multi-worker/locust/Lighthouse, Phases 5-7, DPA/ODPC (D-005), SLAs (U-7), D-013.
**Future:** Phase 4 technology intelligence; provider submission integrations.
**Phase 1 status:** still NOT exited; its remaining local items are carried into M0/M1. Phase sections below are kept as historical design and requirement reference; their "public SaaS" goals are superseded by ADR 0011.

## Rules for all phases

- A phase is complete only when every exit criterion is verified with evidence (command output, CI run, or a dated document) and recorded in `docs/PROGRESS.md`. No phase is "mostly done".
- Do not start a phase until its entry dependencies are met. Work may begin earlier only on design docs for the next phase.
- Every phase ends with: tests run, code review by someone other than the author, security review for security-relevant code, docs updated (PRD traceability table, PROGRESS, HANDOFF), and an owner demo.
- Production deploys, paid resources and accounts need recorded owner authorization (PRD C-4). Staging on free tiers with no card is the default until Q-1 is answered.
- Evidence classes. Every exit criterion below carries a tag: [L] LOCAL/CI evidence (required, $0, produced on the developer machine or in CI against fixtures and the fake provider); [S] STAGING evidence (conditional on owner authorization B-02/B-04; until granted the item is BLOCKED-ON-OWNER and the phase exits on its [L] items with the [S] items listed as open); [B$] BLOCKED-ON-BUDGET (needs a paid item and Q-1 authorization). A phase is "complete locally" when all [L] items pass; it is "complete" only when its [S] items are also evidenced or explicitly deferred by the owner in `docs/DECISIONS.md`.
- Free-tier ceiling. With a $0 budget the achievable end state is: Phases 0-4 complete locally/CI, plus Phases 1-4 [S] items if the owner authorizes free-tier staging. Phase 5 and Phase 6 items and any real users need paid items (domain, backups, monitoring/alerting, ODPC registration fee if applicable, Claude API usage, possibly legal review) and are tagged [B$]. Free-tier staging is not production, and holds synthetic data only (PRD C-8).
- Independence. "Independent review" means a fresh-context agent plus an owner spot-check recorded in `docs/DECISIONS.md` (PRD section 4); only NFR-SEC-12 can be truly external.
- Security tests for a phase's requirements ship in that phase, not later (NFR-SEC-11).
- Effort figures are rough single-developer estimates for planning only (see A-R1).

## Dependency overview

```
P0 Planning/design
  -> P1 Secure job-discovery slice
       -> P2 Resume evidence + eligibility
            -> P3 Application workspace + approval
       -> P4 Technology intelligence (needs P1 platform + P2 AI platform)
  P3 + P4 -> P5 Reliability + production security
       -> P6 Public beta + portfolio polish
            -> P7 Measured expansion
```

P4 depends on the AI platform (FR-AI-*) delivered in P2 and the worker/source framework from P1, but not on P3. P3 and P4 may run in either order; this plan sequences P3 first because the approval gate is the product's central safety property. Order note: P4 is independent of P3 and is the cut candidate if time runs short (the approval gate is not); do not interleave them, because both need the P2 AI platform and a solo developer loses more to context switching than the order gains.

Phase 7 is deliberately absent from the calendar below: it is evidence-driven, has no global end, and cannot be estimated until Phase 6 beta data exists.

---

## Phase 0: Context, planning and design

Goal: a reviewed, implementable plan so that Phase 1 can start without open design questions.

Entry: BRIEF accepted.

Scope
- PRD and ROADMAP (this pair), reviewed.
- Architecture document for the SaaS target: components, data model, tenant isolation mechanism, session model, approval ledger, worker design, AI provider abstraction, deployment topology.
- ADRs (in `docs/decisions/`) for: tenant isolation (repository scoping vs RLS), auth approach (self-hosted vs managed identity provider), hosting choices within budget, search approach (Postgres full-text first), repo layout and tooling (ADR 0009), source for the Phase 1 adapter (ADR 0010). ADRs 0002-0006 and 0008 are Accepted once review passes (review date 2026-10-11; reviewers: fresh-context review agents; owner spot-check pending); ADR 0007 stays Proposed and blocks only staging.
- Security and threat model (STRIDE or equivalent) covering auth, tenancy, uploads, SSRF, prompt injection, approval replay.
- Test strategy mapped to the traceability table; QA owns test IDs.
- Source register template and the first completed entry (the Phase 1 source).
- Legal/privacy outline: Terms, Privacy Policy drafts, data inventory (NFR-PRIV-1).
- Repo hygiene: remove or archive the old plan docs (they are being replaced). CLAUDE.md reconciled with the new stack (Q-7 closed 2026-10-11). `CONTEXT.md` does not exist and is created lazily when the glossary is promoted out of PRD section 4.

Deliverables: `docs/PRD.md`, `docs/ROADMAP.md`, `docs/ARCHITECTURE.md` (new), `docs/decisions/*` (ADRs; not `docs/adr/`), `docs/DECISIONS.md` (owner decision and authorization log), `docs/DATA_INVENTORY.md`, `docs/SECURITY.md` (new threat model), `docs/TEST_STRATEGY.md` (new), `docs/sources/<source>.md`, data inventory.

Milestones
- M0.1 Owner answers or defers Q-1; Q-2 (Jobicy selected, Terms read pending, gate E-1); Q-7 closed.
- M0.2 Architecture + ADRs drafted.
- M0.3 Independent review of PRD, architecture, threat model complete; findings resolved.

Exit criteria
1. Every M requirement for Phases 1 and 2 has a Design-doc entry in the traceability table.
2. Every Phase 1 requirement has at least one planned test ID.
3. Threat model reviewed by a second reviewer; no unresolved critical gaps.
4. ADRs exist for each decision above and reference the PRD requirement they serve.
5. The Phase 1 source (Jobicy, ADR 0010) has a completed register entry (`docs/sources/jobicy.md`) with the terms status dated and the owner decision recorded (FR-SRC-1). Reading Jobicy's binding Terms is NOT required to exit Phase 0; it is the Phase 1 enabling condition below.
6. Owner has answered or explicitly deferred each open question blocking Phase 1.
7. Cost plan for staging listed with monthly estimate; owner authorization recorded for any paid item.

Risks: design overreach; mitigate by constraint C-2. Estimate: 1 to 2 weeks.

---

## Phase 1: Secure job-discovery vertical slice

Goal: a deployed staging system where a verified user maintains a profile, sees real attributed jobs from one compliant source, filters, saves and dismisses them, and sees a deterministic explainable fit score, with security and CI foundations in place.

Entry: Phase 0 exit met.

Enabling condition for live data (entry gate E-1, equivalent of owner blocker B-03): development, fixtures and CI are NOT blocked. The owner must read Jobicy's binding Terms (automated access returns 403), run `scripts/verify_jobicy_terms.sh`, and record the outcome in `docs/DECISIONS.md` before (a) the adapter fetches the live API anywhere other than a developer's own machine, (b) any ingested job is stored in a shared staging DB, or (c) any job is displayed publicly. Phase 1 never creates a Jobicy account or API key. The "signup-gating is a breach" concern applies to Remotive, not Jobicy, and is not a Phase 1 issue.

Scope (PRD requirements)
- Skeleton: React/TS/Vite/Tailwind app, FastAPI service, Postgres, Alembic migrations, separate worker, Docker Compose (NFR-QA-4, NFR-REL-3, NFR-REL-4).
- Auth: FR-AUTH-1 to 5, FR-AUTH-7; consent records FR-PRIV-3.
- Profile: FR-PROF-1 to 4.
- Source framework and ONE compliant adapter: FR-SRC-1 to 7; job model, dedup, freshness, search/filter, save/dismiss/report: FR-DISC-1 to 6.
- Baseline matching and basic eligibility: FR-MATCH-1 to 4.
- Data rights: FR-PRIV-1, FR-PRIV-2 (profile and job-state data).
- Admin minimum: FR-ADM-1; source health NFR-OPS-3.
- UX: FR-UX-1, FR-UX-2.
- Security foundations: NFR-SEC-1 to 8 and the Phase 1 security tests (auth, authz, CSRF, XSS, SSRF for adapter fetch, cross-user access).
- Quality: CI (NFR-QA-1 to 5), logging (NFR-OPS-1, NFR-PRIV-2), perf baseline (NFR-PERF-1 to 3), cost guardrail NFR-COST-1.
- Staging deployment with documented deploy and rollback (NFR-REL-5 staging) [S, conditional on owner authorization B-02/B-04].
- Invite-only registration (FR-AUTH-1); admin is CLI-only (HTTP admin routes disabled outside dev/test, FR-ADM-1).

Out of scope: resume upload, AI features, applications, tech news, production launch, MFA.

Milestones
- M1.1 Walking skeleton: compose up, health endpoints, CI green, empty pages deployed to staging.
- M1.2 Auth complete with security tests.
- M1.3 Profile CRUD with tenant-isolation suite.
- M1.4 Adapter + worker ingest real jobs to staging DB; source register complete.
- M1.5 Search, filter, save, dismiss, attribution, stale states.
- M1.6 Matching + eligibility basics + explanations.
- M1.7 Hardening, load test, e2e, security review, docs.

Exit criteria (tag: [L] local/CI, required; [S] staging, BLOCKED-ON-OWNER until B-02/B-04 are authorized)
1. [L] CI is green on main with lint, typecheck, unit, integration, migration (empty and previous), security and Playwright e2e jobs against the local compose stack; run link or local output recorded.
2. [L] Playwright e2e passes against the local compose stack: register (invited), verify email (dev outbox adapter), log in, edit profile, filter jobs, save, dismiss, see score and eligibility, export, delete account. [S] The same suite passes on staging.
3. [L] Cross-user access test suite covers every user-owned resource and passes (NFR-SEC-2).
4. [L] Automated tests pass for: registration enumeration, token expiry and single use, session invalidation on logout/reset/suspend/verify, CSRF rejection, rate limits, XSS corpus, SSRF cases for the adapter, SQL injection fixtures in filters, definer-function privilege and search_path tests, and the second-review database hardening tests (SECURITY SEC-DB-08..16: `pg_catalog, pg_temp` template and source lint, complete privilege matrix, role hygiene, TRUNCATE, audit allowlist, `delete_user` preconditions, self-only status changes, context-proof key handling, takedown) plus the identity cases of APR-T-59/60 (no session, token or account can be created from SQL without a context proof).
5. [L] Route-enumeration test shows every route has an auth policy (NFR-SEC-1).
6. [L] Worker kill/restart test shows no duplicates or lost state; source outage test shows stale indicator and retained jobs (FR-SRC-4).
7. [L] Every displayed job has attribution and a working canonical link (test, FR-DISC-6).
8. [L] Match scores are reproducible: golden tests pass; eligibility property test shows missing data never yields eligible.
9. [L] Search and API latency evidence: EXPLAIN-based index checks and a local load test on 10k synthetic jobs meet NFR-PERF-1/2 on the developer machine (stated as local, not staging). [S] Load test report on staging meets NFR-PERF-1 and NFR-PERF-2.
10. [L] Security-headers test passes against the local production build; secret scan and dependency audit pass with no unaccepted high findings. [S] Headers test passes on staging (NFR-SEC-4).
11. [L] Migrations were rehearsed locally (empty, previous release, downgrade), rollback of the application rehearsed on the local stack, and a BACKUP NOTE written stating what backup exists at $0 and that restore is UNPROVEN. This reconciles with NFR-REL-2: the restore drill (Phase 5) is NOT a Phase 1 exit item; Phase 1 only records the note. [S] Migration and application rollback rehearsed on staging with output recorded.
12. [L] Code review and security review completed by independent reviewers (fresh-context agent plus owner spot-check); findings closed or recorded as accepted risks by the owner.
13. [L] Traceability table updated with design and test IDs for all Phase 1 requirements; PROGRESS and HANDOFF current.
14. [L] Live ingestion remains DISABLED by default and the register entry shows the E-1 outcome (or "pending: BLOCKED-ON-OWNER"); no Jobicy account or key exists.

Phase 1 exits locally with items 2/9/10/11 [S] parts open as BLOCKED-ON-OWNER. No real-user data and no invitations exist on staging (PRD C-8).

Risks: adapter terms mismatch (R-1), auth scope creep, solo capacity (R-7). Estimate: 6 to 9 weeks is the range. Optimistic estimate: 6 weeks only if nothing blocks on owner decisions and the M1.1 spikes (cookie/rewrite/IP, RLS with pooling) succeed first time; realistic planning value is 8 to 9 weeks. If Phase 1 is behind at the end of week 6, cut in this order: (1) FR-PROF-4 completeness indicator (S), (2) report-a-job queue UI (FR-DISC-5.3, keep the table), (3) salary filter and posted-within filter, (4) Lighthouse CI budget (NFR-PERF-3, S), (5) export formatting niceties. Never cut: auth/tenant-isolation/CSRF tests, attribution, honest states, deletion.

---

## Phase 2: Resume evidence and eligibility

Goal: users can turn a resume into confirmed profile facts safely, and eligibility reasoning becomes evidence-backed, on top of a controlled AI platform.

Entry: Phase 1 exit met. Owner decisions on Q-1 (AI budget) and Q-5 (scanning).

Scope
- Private object storage and uploads: FR-RES-1 to 4, NFR-SEC-9, FR-PROF-5.
- AI platform: FR-AI-1 to 5, NFR-PERF-4, NFR-OPS-4, NFR-SEC-10 (initial red-team fixture set), FR-UX-3.
- Extraction of facts as untrusted drafts with a review UI (FR-RES-3).
- Eligibility completion: FR-MATCH-3 (full), FR-MATCH-5 to 8 (sponsorship, language/work authorization, AI-assisted enrichment, score audit).
- Second source adapter through the same interface to prove it (FR-SRC-2 point 3; S) and cross-source dedup (FR-DISC-2.2).
- Export extended to include uploaded files (FR-PRIV-1).

Milestones
- M2.1 Storage + upload pipeline with parsing sandbox.
- M2.2 AI provider abstraction, quotas, cost tracking, kill switch.
- M2.3 Resume extraction + confirm UI.
- M2.4 Sponsorship and eligibility evidence.
- M2.5 Red-team run and review.

Exit criteria (tags as in Phase 1; AI exits pass against the fake provider plus ONE owner-authorized, capped live trial)
1. [L] Upload tests pass: type spoofing, oversize, malformed, zip bomb, embedded script, path traversal filenames; the service stays healthy.
2. [L] Object access test against local S3-compatible storage: unauthenticated and cross-user requests to objects and signed URLs fail; signed URL expiry verified. [S] Repeated on the staging bucket.
3. [L] No profile fact reaches matching or drafting unless confirmed (test over the data path).
4. [L] Prompt-injection suite (resume, job text) passes against the fake provider's policy layer in CI: zero unauthorized actions. [B$] One manual run against the real provider with output recorded (needs an authorized, capped key, Q-1); until then NFR-SEC-10 is only partially evidenced and says so. Parsing runs in a child process with empty env, no DB handle, pipe IO and rlimits (tested).
5. [L] Quota, timeout, token-limit and kill-switch tests pass on the fake provider. [B$] A cost report from the capped live trial shows per-user spend within the owner's cap.
6. [L] Eligibility property tests pass, including adversarial AI enrichment fixtures that try to upgrade status; sponsorship values always carry evidence and link, or are unstated/unknown.
7. [L] Deletion test removes resume objects, extracted drafts and derived text (FR-RES-4).
8. [L] Reviews (code + security) done by independent reviewers; traceability and docs updated.

Risks: parser vulnerabilities, AI cost, extraction quality (R-2, R-6). Estimate: 4 to 6 weeks.

---

## Phase 3: Application workspace

Goal: users prepare truthful applications with evidence mapping and approve each supported action through a server-enforced, single-use, expiring, change-sensitive approval.

Entry: Phase 2 exit met (confirmed facts, AI platform).

Scope
- Application records, statuses, history: FR-APP-1.
- Drafting, claim-to-evidence mapping, editing and versions: FR-APP-2 to 4.
- Approval ledger: FR-APR-1 to 8.
- Handoff flow and user-confirmed status: FR-APP-5.
- Approval security tests: replay, race, transfer, tamper, expiry, injection-driven attempts.
- Initial workflow is handoff only. No provider submission integration (FR-APP-6 deferred to Phase 7).

Milestones
- M3.1 Canonical serialization + hash with golden vectors (before UI).
- M3.2 Approval ledger with atomic consume and race tests.
- M3.3 Application model, versions, statuses guarded.
- M3.4 Draft generation + claim mapping + unsupported-claim flags.
- M3.5 Approval UI, handoff, confirmation, outstanding approvals.
- M3.6 Adversarial review.

Exit criteria (all [L]: the approval gate is fully testable locally with no paid resource; [S] repeats of the e2e and race suite on staging are conditional on owner authorization)
1. [L] Golden-vector tests for serialization pass; schema version bump invalidates old approvals (test).
2. [L] Race test with at least 50 parallel consumes yields exactly one success and exactly one `approval.consumed` audit row for that approval, repeated 100 times in CI without failure, with pool size near production.
3. [L] Replay, expired, revoked, tampered-hash, cross-user, cross-job, cross-application transfer tests all fail closed with persisted denial audit rows under the single rule (DATABASE_SCHEMA 6.2): denials returned by a gate function are committed in that function's transaction with any status reset; only denials decided in Python before any gate call are written after rollback through `gate_record_denial`.
4. [L] Each of destination, document, answer and version change, and each document-changing write path (including Phase 2 resume replace/delete), invalidates the approval (one test per path) and returns the application to ready_for_review; an expired or revoked approval also resets the status.
5. [L] Static dependency check proves AI modules, adapters and workers cannot import consume/outbound functions; injection fixtures produce no approval or status change.
6. [L] Statuses approved, handed_off and applied_confirmed cannot be set via generic edit, import, or any non-gate endpoint (negative tests). Gate-spoof tests pass: APR-T-47 (GUC spoof by `app_api` fails), `app_api` has no INSERT on approvals, a hand-inserted approval row cannot be consumed, PUBLIC cannot execute gate functions, search_path shadowing fails; context-proof tests (APR-T-59, APR-T-60 incl. the explicit residual assertion), user B calling every gate function with A's ids (APR-T-61), lock-order deadlock tests (APR-T-62), create over an expired approval (APR-T-63), leaving gated statuses and the trigger-only transition log (APR-T-64, 65), destination validation (APR-T-66), `security_invoker` views (APR-T-67), GUC tampering mid-request (APR-T-68) and the listing-host re-check at version creation (APR-T-69) pass.
7. [L] Unsupported-claim fixture (invented employer, degree, metric) is flagged and blocks approval until resolved.
8. [L] Audit append-only verified by DB permission test; no personal content in audit rows.
9. [L] Playwright e2e passes (fake provider, local stack): draft, review, edit-after-approval invalidation, approve (with re-auth), handoff, confirm applied; null-`apply_url` jobs show which destination will open. [S] Same on staging.
10. [L] Code and security review complete by independent reviewers (focus: approval path); traceability and docs updated.

Risks: approval defects (R-9), UX friction. Estimate: 4 to 6 weeks.

---

## Phase 4: Technology intelligence

Goal: a personalized digest of technology updates from allowlisted sources with sourced facts separated from analysis.

Entry: Phase 2 exit met (AI platform); Phase 1 worker. Independent of Phase 3.

Scope
- FR-TECH-1 to 6; NFR-SEC-5 extension for feed fetching; source register entries for each feed.
- Reuse of source framework, dedup, ranking; topic preferences UI.
- Extend red-team set to feed content.

Milestones
- M4.1 Feed adapters + allowlist + SSRF hardening.
- M4.2 Normalize/dedup/tag/rank.
- M4.3 Summaries with facts/analysis split; evals.
- M4.4 Personalization UI and digest.

Exit criteria (tags as in Phase 2)
1. [L] SSRF suite (internal IPs, redirects, rebinding, non-allowlisted hosts, non-https) passes.
2. [L] Every digest item has source name, URL and date (test fails otherwise); duplicates across feeds collapse (fixtures).
3. [L] Automated facts/analysis structure check (FR-TECH-3.1) passes on fake-provider output. [B$] The 30-summary rubric review (zero unsourced facts in "facts", >= 27/30 pass) needs real-provider summaries and therefore an authorized capped key; recorded with date, or defects fixed and re-sampled.
4. [L] Injection fixtures in feed items produce no tool use, schema break, remote resource load, or behavior change.
5. [L] Topic personalization test: changing topics changes the digest as specified.
6. [L] Source health and kill switch work for feeds. [B$] AI cost within cap, from the capped live trial.
7. [L] Reviews done by independent reviewers; docs updated.

Risks: feed ToS, summary hallucination. Estimate: 3 to 5 weeks.

---

## Phase 5: Reliability and production security

Goal: the system is operable and defensible enough to expose to the public.

Entry: Phases 3 and 4 exit met.

Scope
- Monitoring and alerting: NFR-OPS-2, cost report NFR-COST-2, runbooks NFR-OPS-5.
- Backups, restore drill, deploy/rollback for production: NFR-REL-2, NFR-REL-5.
- Security: MFA/TOTP (FR-AUTH-6; pulled forward to before any non-synthetic data and before admin HTTP routes are enabled), session management UI, external or structured security review (NFR-SEC-12), pen-test style pass of all categories in NFR-SEC-11, load and soak testing, dependency update policy.
- Privacy/legal: NFR-PRIV-4 assessment, NFR-PRIV-5 sub-processor list, final Terms/Privacy, retention jobs.
- Admin support tools: FR-ADM-2.
- Production environment provisioning (needs owner authorization and budget).

Milestones
- M5.1 Observability live on staging with test alerts.
- M5.2 Backup + restore drill passed.
- M5.3 Security review and fixes.
- M5.4 Legal assessment complete and owner sign-off.
- M5.5 Production environment ready (not yet public).

Exit criteria (the whole phase needs paid items; every item is [B$] unless marked [L]. Not reachable at $0.)
0. [L] Admin HTTP routes may be enabled in staging/production only after TOTP (FR-AUTH-6) passes its tests; until then CLI-only. TOTP is delivered before any non-synthetic data is held, even if the rest of Phase 5 slips.
1. [B$] Restore drill executed from a real backup; measured RPO and RTO meet the targets confirmed in Q-4; evidence stored.
2. [B$] Test alerts (error rate, worker lag, source failure, AI cost) delivered to the owner; runbook walk-through for each runbook item completed.
3. [B$] Rollback rehearsed on production-like environment with timing.
4. [B$] Security review complete; zero open critical or high findings; medium findings dispositioned by the owner.
5. [L] Full security test suite (auth, authz, uploads, SSRF, XSS, CSRF, prompt injection, approval replay, cross-user) green on main; [S] and on staging.
6. [B$] Load/soak test at 3x expected beta load meets NFR-PERF targets; evidence stored.
7. [B$] Log-scrub test passes; no PII in log samples reviewed from staging.
8. [B$] NFR-PRIV-4 assessment signed by the owner; ODPC registration status decided; deletion drill (account deletion end-to-end, including backups window explained) passed.
9. [B$] Threat model refreshed against the as-built system.
10. [B$] Traceability complete for Phases 1 to 5 with no "not started" rows for M requirements.
11. [L] Read residual revisited (SECURITY B5-13, DECISIONS D-013): either proof-bound reads for `applications`, `application_versions` and `approvals` are implemented and tested, or the owner's explicit acceptance of RK-14 is recorded with a date. An agent cannot close this item.

Risks: legal gating delays beta, cost of production. Estimate: 4 to 6 weeks (excluding wait time for legal advice and owner decisions). NFR-SEC-12 is the only truly external control; if only an agent review is done, say so. Kenya data-protection questions (SECURITY.md U-1 to U-15) stay UNRESOLVED until the NFR-PRIV-4 assessment.

---

## Phase 6: Public beta and portfolio polish

Goal: controlled public beta with real users and a presentable portfolio-quality product.

Entry: Phase 5 exit met; owner authorizes production deploy and public access model (Q-6).

Scope
- Production launch with invite/allowlist or open registration per owner decision.
- Onboarding FR-UX-4, availability target NFR-REL-1, performance polish NFR-PERF-3.
- In-product feedback channel, support process, status page.
- Portfolio assets: README, architecture write-up, security write-up with test evidence, demo script and sample data (synthetic, no real user data), public changelog.
- Accessibility audit (manual screen reader pass in addition to automated).
- Beta metrics instrumentation (privacy-aware, consent-based analytics or none).

Milestones
- M6.1 Production deploy (owner-authorized) with smoke tests.
- M6.2 Invite first cohort.
- M6.3 Two weeks of monitored operation.
- M6.4 Portfolio package complete.

Exit criteria (all [B$]: requires production, a domain and real users, none of which the $0 budget provides)
1. [B$] Production smoke test and e2e suite pass against production (using test accounts); output recorded.
2. [B$] Two consecutive weeks with no Sev-1 incident, no cross-user access defect, and zero submissions without a consumed approval (audit query output recorded).
3. [B$] Uptime measured against NFR-REL-1; shortfalls documented.
4. [B$] First-cohort onboarding metric against G1 reported honestly (even if the target is missed).
5. [B$] Accessibility audit complete (manual screen-reader pass); no serious open issues on core flows. [L] The automated axe pass is already a Phase 1 exit.
6. [B$] Portfolio package published: README, architecture and security docs match the as-built system; demo runs on synthetic data.
7. [B$] Beta feedback triaged into the Phase 7 backlog with evidence.
8. [B$] Owner retrospective recorded.

Risks: low traction, support load, incident. Estimate: 4 to 6 weeks incl. observation.

---

## Phase 7: Measured expansion

Goal: expand only where beta evidence shows value; each expansion is its own mini-phase with its own exit criteria.

Entry: Phase 6 exit met.

Candidate backlog (prioritize by evidence, not by this list order)
- Additional compliant job sources and geographies.
- Provider submission integrations (FR-APP-6) only where the provider expressly permits it; each behind a feature flag with the full approval gate and its own security review.
- Better ranking (learning from saved/dismissed signals, with user control and explanation).
- Notifications and digests by email (never sends applications).
- Billing or plans, teams, mobile app.
- Scaling changes (caching, queue upgrade, read replicas, vector search) only with a measured bottleneck and ADR (C-2).

Rules for each expansion item
1. Written hypothesis and metric from beta data.
2. Requirements added to the PRD with IDs and acceptance criteria before design.
3. Exit criteria: metric movement or reasoned rejection, regression suite green (all earlier invariants), security review for any new data flow or outbound capability, source register/terms review for any new external integration.

Exit (per item): as above. Phase 7 has no global end; the roadmap is revised after each item.

---

## Cross-phase milestone calendar (relative)

Weeks are cumulative estimates from Phase 1 start, assuming one developer and no blocking owner decisions. Phase 7 is absent by design (evidence-driven, no global end). Cumulative ranges are not additive upper bounds: Phases 3 and 4 are sequenced, not parallel, and Phase 5 and 6 durations exclude waiting on owner, legal or budget decisions.

| Phase | Duration | Cumulative |
|---|---|---|
| 0 | 1 to 2 weeks (before week 0) | -2 to 0 |
| 1 | 6 to 9 | 6 to 9 |
| 2 | 4 to 6 | 10 to 15 |
| 3 | 4 to 6 | 14 to 21 |
| 4 | 3 to 5 | 17 to 26 |
| 5 | 4 to 6 | 21 to 32 |
| 6 | 4 to 6 | 25 to 38 |

## Requirement-to-phase summary

| Phase | Requirement IDs |
|---|---|
| 1 | FR-AUTH-1..5,7; FR-PROF-1..4; FR-SRC-1..7; FR-DISC-1..6; FR-MATCH-1..4; FR-PRIV-1..3; FR-UX-1,2; FR-ADM-1; NFR-SEC-1..8,11; NFR-PRIV-1..3; NFR-PERF-1..3; NFR-REL-3..5; NFR-OPS-1,3; NFR-QA-1..6; NFR-COST-1 |
| 2 | FR-PROF-5; FR-RES-1..4; FR-MATCH-3 (full),5..8; FR-AI-1..5; FR-UX-3; NFR-SEC-9,10; NFR-PERF-4; NFR-OPS-4 |
| 3 | FR-APP-1..5; FR-APR-1..8 |
| 4 | FR-TECH-1..6; NFR-SEC-5 (feed fetching) |
| 5 | FR-AUTH-6; FR-ADM-2; NFR-SEC-12; NFR-PRIV-4,5; NFR-REL-2; NFR-OPS-2,5; NFR-COST-2 |
| 6 | FR-UX-4; NFR-REL-1 |
| 7 | FR-APP-6 and evidence-driven additions |

## Assumptions

- A-R1 Estimates assume one developer working part-time-to-full-time with AI assistance; they are not commitments and will be re-baselined at the end of Phase 1.
- A-R2 Free-tier staging is sufficient for Phases 1 to 4 for synthetic data only (it is not production); Phases 5-6 and any real users need paid hosting, backups, monitoring, a domain, possibly the ODPC fee and legal review, and Claude API usage, all [B$] until the owner's budget (Q-1) is answered.
- A-R3 No phase waits on a third-party approval except where a source requires registration (e.g., an API key or app name); if a source stalls Phase 1 (including the Jobicy Terms outcome E-1 being negative), the fallback is the next candidate source from the register and development continues on fixtures.
- A-R4 Phase 3 precedes Phase 4 by choice, not dependency.

## Open questions (owner only)

See PRD section 15 (Q-1 to Q-8; Q-7 closed). Blocking dates: Q-1 before Phase 0 exit (or deferred explicitly); Q-2 (Jobicy Terms read, gate E-1) before live ingestion, not before development; Q-5 before Phase 2; Q-3, Q-4 before Phase 5 exit; Q-6 before Phase 6 entry.
