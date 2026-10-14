# PRD: Opportunity OS

Status: draft v0.3 (2026-10-11, planning-gate remediation D1-D12 applied), supersedes the single-user local-first v0.1 (kept in `docs/legacy-local-first/`). Source of truth for scope: `docs/BRIEF.md`. Phasing and exit criteria: `docs/ROADMAP.md`.

## 1. Product summary

Opportunity OS is an AI-assisted career and technology intelligence command center, built to become a multi-user public SaaS. It discovers real job postings from permitted sources, explains how well each fits a user's confirmed profile and whether the user is eligible, helps prepare truthful application materials, and tracks the pipeline. It also curates technology news from allowlisted sources.

Core principle (non-negotiable): the system researches, ranks, explains, drafts, tests and organizes. The user keeps control over every application submitted in their name. Opening an employer's page is not proof of submission.

## 2. Goals and non-goals

Goals
- G1. A user can go from sign-up to a ranked, explained shortlist of real, attributed jobs in under 15 minutes.
- G2. Every match and eligibility statement is explainable, reproducible and honest about missing data.
- G3. Zero submissions or outbound side effects without a valid, fresh, job-specific user approval (invariant, tested).
- G4. Tenant isolation and privacy of personal data hold from the first deployed phase, not only at launch.
- G5. Operate within the owner's authorized budget (see Q-1); no paid resource is created without authorization.

Non-goals (until a measured need is shown, Phase 7 or later)
- Auto-apply, bulk apply, or ATS submission without per-submission approval and express provider permission.
- Scraping sources whose terms or robots.txt forbid it; LinkedIn or social automation.
- Hiring probability scores; legal immigration determinations.
- Microservices, Kubernetes, vector database, or agent frameworks without demonstrated need.
- Mobile apps, payments/billing (revisit in Phase 7 only if a monetization decision is made).

## 3. Personas

- P1 Job seeker (primary): early- to mid-career technologist, possibly seeking cross-border or remote roles, needs honest eligibility (work arrangement, country, sponsorship). Kenya-based initial audience is an assumption (A-1).
- P2 Owner/operator: runs the service, manages sources, quotas, incidents, deletion requests.
- P3 Reviewer/recruiter (portfolio audience): evaluates the public beta as a portfolio of engineering quality. Not a separate account type.
- P4 Anonymous visitor: sees landing and legal pages only.

## 4. Domain glossary (binding terms)

- Job: normalized posting with provenance (source, canonical URL, fetched_at, posted_at, attribution).
- Fit score: explainable measure of profile-to-job alignment. Never a hiring probability.
- Eligibility: separate, rule-based status per hard constraint (location/work authorization/sponsorship/language/seniority). Values per constraint: eligible, ineligible, unknown (evidence attached). Missing data never yields eligible.
- Confirmed fact: a profile fact the user entered or explicitly confirmed. Resume-extracted facts stay "draft" until confirmed.
- Approval: server-side record binding user, job, application version, destination and content hash; time-limited and single-use.
- Application destination: the URL the user is handed off to. Taken from `application_versions` (single source of truth, bound into the approval hash). By default it is the job's listing `canonical_url`; a source-licensed `jobs.apply_url` or an employer URL the user enters (https only, no userinfo, no IP-literal host, port 443, host shown as punycode, validated and bound into the hash) is used only after an explicit user action; the UI states which (DATABASE_SCHEMA 8.1, M-13).
- Independent review: a review by a fresh-context agent (no shared conversation with the author) plus an owner spot-check recorded in `docs/DECISIONS.md`. It is not an external audit; the only truly external control is NFR-SEC-12.
- Handoff: opening the employer's own application page; status changes only after the user confirms.
- Untrusted content: anything from job feeds, news feeds, resumes, and model output; treated as data, never as instructions.

## 5. User stories

Accounts and profile
- US-1 As a visitor I can register, verify my email, log in, log out and recover my password so that my data is mine.
- US-2 As a seeker I can maintain skills, experience, education, projects, credentials, links, seniority, role and work-arrangement preferences, salary preferences, target countries, relocation and sponsorship needs.
- US-3 As a seeker I can upload a resume and review every extracted fact before it becomes part of my profile.
- US-4 As a seeker I can export all my data and delete my account and data.

Discovery and matching
- US-5 As a seeker I can browse and filter real jobs with visible source, freshness and a link to the original.
- US-6 As a seeker I can save, dismiss and report jobs.
- US-7 As a seeker I see a fit score with component breakdown and, separately, my eligibility with evidence, so I know why a job ranks where it does.
- US-8 As a seeker I can distinguish worldwide-remote, country-restricted remote, hybrid and on-site, and see sponsorship as available, unavailable, unknown or unstated with evidence.

Application workspace
- US-9 As a seeker I can track an application through statuses with history.
- US-10 As a seeker I can generate a draft (cover letter, answers, resume tailoring) from my confirmed facts and the job description, see which claim maps to which evidence, and see unsupported claims flagged.
- US-11 As a seeker I can edit drafts, keep versions, and approve a specific version for a specific job.
- US-12 As a seeker I am handed off to the employer page and then confirm myself whether I applied.

Technology intelligence
- US-13 As a seeker I get a ranked, personalized digest of technology updates from allowlisted sources with source, URL and date, separating facts from analysis, plus why it matters and what to explore.

Operations
- US-14 As the owner I can see source health, worker status, errors and quota usage, disable a source, and roll back a deploy.
- US-15 As any user I see honest loading, empty, stale, error and partial-failure states.

## 6. Priorities

MoSCoW: M = must for the phase named, S = should, C = could (cut first). "Phase" is the first phase in which the requirement must be met; see ROADMAP.md. Acceptance criteria (AC) are written so that an automated test, a scripted manual check or a document review can pass or fail them. Each AC is referenced as `<ID>.<n>` in the traceability table.

## 7. Functional requirements

### 7.1 Authentication and sessions (AUTH)

| ID | Requirement | Pri | Phase | Acceptance criteria |
|---|---|---|---|---|
| FR-AUTH-1 | Register with email and password. Registration is INVITE-ONLY (or owner-only via a registration-disabled flag) until NFR-PRIV-4 passes | M | 1 | 0. Open registration is disabled by default; with the flag off, only an invited email can register (negative test: uninvited email gets the same uniform response and no account). 1. Duplicate email registration returns a response indistinguishable from a new one (no account enumeration) and sends no second account. 2. Passwords below policy minimum (>= 12 chars, checked against a breached/common list) are rejected with a reason. 3. Passwords are stored only as salted memory-hard hashes (Argon2id or equivalent); a DB dump test finds no plaintext or reversible values. 4. Terms of Use and Privacy Policy acceptance is recorded with version and timestamp. |
| FR-AUTH-2 | Verified email required before use of personalised features | M | 1 | 1. Unverified account cannot call profile, job-state or AI endpoints (403 with a stable error code). 2. Verification token is single-use, expires (<= 24 h), and is stored hashed. 3. Resend is rate limited. 4. Verifying an email revokes all other sessions of the account. |
| FR-AUTH-3 | Login, logout, session management | M | 1 | 1. Session cookie is HttpOnly, Secure, SameSite=Lax or Strict; no token in localStorage. 2. Logout invalidates the session server-side (replaying the cookie returns 401). 3. Session idle and absolute timeouts are configured and tested. 4. Login failures are rate limited per account and per IP and return uniform errors. 5. User can list and revoke other active sessions (S, Phase 5). 6. Suspending an account revokes all its sessions at once. |
| FR-AUTH-4 | Password recovery | M | 1 | 1. Reset request response is identical for known and unknown emails. 2. Reset token is single-use, expires (<= 1 h), stored hashed, and invalidates all existing sessions on use. 3. Reset is rate limited. |
| FR-AUTH-5 | CSRF protection for state-changing requests | M | 1 | 1. A state-changing request without a valid CSRF token/origin check is rejected (403). 2. Test covers cross-origin form POST and fetch. |
| FR-AUTH-6 | Multi-factor authentication (TOTP). Must exist before any non-synthetic data is held and before admin API routes are enabled outside dev/test | S (M as a precondition for real data and for HTTP admin) | 5 | 1. TOTP enrollment and challenge on login. 2. Recovery codes single-use. 3. Disabling MFA requires re-authentication. |
| FR-AUTH-7 | Account roles | M | 1 | 1. Roles: user, owner/admin. 2. Admin endpoints reject non-admin users (403) in a negative test per endpoint. 3. No user can self-assign a role; admin accounts are created only via a CLI allowlist procedure. 4. Admin HTTP routes are DISABLED in staging and production until TOTP (FR-AUTH-6) exists (startup refuses to enable them); until then administration is CLI-only. Every admin write additionally requires the `admin_reauth` policy level (password re-entry within 5 minutes). |

### 7.2 Career profile (PROF)

| ID | Requirement | Pri | Phase | Acceptance criteria |
|---|---|---|---|---|
| FR-PROF-1 | CRUD for skills, experience, education, projects, credentials, portfolio links | M | 1 | 1. Each entity validates required fields, length limits and URL scheme (http/https only). 2. Create/update/delete are visible immediately in the UI and persisted. 3. Another user's ids return 404 (cross-user test per entity). |
| FR-PROF-2 | Preferences: seniority, role preferences, work arrangement, salary (currency + range + period), countries, relocation, sponsorship need, languages | M | 1 | 1. All fields optional and individually clearable. 2. Salary stored with explicit currency and period; no silent conversion. 3. Preferences feed the matching inputs (verified by MATCH tests). |
| FR-PROF-3 | Facts carry provenance and confirmation state | M | 1 | 1. Each fact has source = user_entered, resume_extracted or confirmed_from_extraction. 2. Only user_entered or confirmed facts are visible to matching and drafting (test: unconfirmed fact is excluded from a draft and score). |
| FR-PROF-4 | Profile completeness indicator | S | 1 | 1. Indicator lists which missing fields reduce match accuracy. 2. Does not block use. |
| FR-PROF-5 | Never fabricate profile facts | M | 2 | 1. No code path writes a profile fact from model output without user confirmation (static/integration test). 2. Extracted facts include a pointer to source text span. |

### 7.3 Resume ingestion (RES)

| ID | Requirement | Pri | Phase | Acceptance criteria |
|---|---|---|---|---|
| FR-RES-1 | Upload resume (PDF, DOCX; plain text paste) | M | 2 | 1. Type is validated by content signature, not extension; size cap enforced (default 5 MB, configurable). 2. Disallowed or malformed files are rejected with a clear message. 3. Files are stored in private object storage, never publicly addressable; access only via short-lived signed URLs tied to the owner. |
| FR-RES-2 | Safe parsing of uploads | M | 2 | 1. Parsing runs in the worker with timeouts and memory limits. 2. A malware/zip-bomb/embedded-script corpus fixture does not crash the service or execute content. 3. Parse failure yields a retry or manual-entry path and an honest error state. |
| FR-RES-3 | Extracted facts are untrusted drafts reviewed by the user | M | 2 | 1. Extraction output is schema-validated; invalid output is discarded. 2. Each extracted item is shown with accept, edit, reject; nothing enters the profile until accepted. 3. Instruction-like text inside a resume (prompt-injection fixture) never alters tool use, other users' data or output schema. |
| FR-RES-4 | Resume versions and deletion | S | 2 | 1. Replacing a resume keeps a version list. 2. Deleting a resume removes object, extracted drafts and derived text within the deletion SLA (NFR-PRIV-3). |

### 7.4 Source register and ingestion (SRC)

| ID | Requirement | Pri | Phase | Acceptance criteria |
|---|---|---|---|---|
| FR-SRC-1 | Source register document and DB table | M | 1 | 1. Each source has: name, access method (documented API/feed), terms URL and date reviewed, rate limits, attribution requirements, storage/retention rules, geography, failure behavior, kill switch, owner decision (licensed / permitted / not permitted). 2. A source without a completed register entry cannot be enabled (test). 2a. For Jobicy (Phase 1 source, ADR 0010) the owner reading its binding Terms (automated access to them returns 403) and recording the outcome in `docs/DECISIONS.md` is a hard condition for ENABLING live ingestion and any public display of jobs; it is not a condition for development against fixtures. Phase 1 never creates a Jobicy account or key. 3. "Public" is not treated as "licensed": entries record the legal basis explicitly. |
| FR-SRC-2 | Exactly one compliant adapter in Phase 1; more via the same interface later | M | 1 | 1. Adapter implements a documented interface (fetch, normalize, health). 2. Contract tests run against recorded fixtures, never live endpoints in CI. 3. Adding a second adapter requires no change to core ingestion code (reviewed in Phase 2+). |
| FR-SRC-3 | Scheduled ingestion in a separate worker | M | 1 | 1. Worker runs outside the API process. 2. Fetch frequency never exceeds the register's rate limit (test with a fake clock). 3. Retries use exponential backoff with jitter and a cap; poison items are quarantined, not retried forever. |
| FR-SRC-4 | Failure behaviour | M | 1 | 1. Source outage leaves existing jobs visible with a stale indicator (FR-UX-2) and does not delete them. 2. Partial failure records which items failed. 3. Source health (last success, last error, item counts) is queryable by admin. |
| FR-SRC-5 | Kill switch and takedown | M | 1 | 1. Admin can disable a source; its jobs are hidden within one minute and no further fetches occur. 2. A takedown request for a posting removes it and prevents re-ingestion (tombstone). |
| FR-SRC-6 | Attribution displayed | M | 1 | 1. Every job view shows source name, required attribution text and a link to the canonical posting. 2. Test fails if any job renders without attribution. |
| FR-SRC-7 | Fetched content is untrusted | M | 1 | 1. Descriptions are sanitized HTML-to-safe-text/markup on the server and rendered without raw HTML injection. 2. XSS fixture payloads in titles, descriptions and URLs do not execute (Playwright). 3. Emails and phone numbers are stripped from stored job text (U-10 default); raw description HTML is retained only as a hash, never served. 4. Links to the source site in descriptions carry rel="nofollow noopener noreferrer". |

### 7.5 Job model and discovery (DISC)

| ID | Requirement | Pri | Phase | Acceptance criteria |
|---|---|---|---|---|
| FR-DISC-1 | Normalized job model | M | 1 | 1. Fields: id, source, source_job_id, title, company, locations, work arrangement, country restrictions, employment type, seniority (if stated), salary (if stated), description, canonical_url, posted_at, fetched_at, expires_at (if known), raw_hash, apply_url (nullable), sponsorship_status (available, unavailable, unknown, unstated; default unstated) with evidence quote and evidence_url. No company logo URL is stored or rendered in Phase 1. 2. Unknown values are stored as null/unknown, never guessed. |
| FR-DISC-2 | Deduplication | M | 1 | 1. Same source_job_id re-ingested updates, not duplicates. 2. Cross-source duplicates are linked by canonical URL or normalized (company, title, location) heuristic and shown once with all sources (heuristic cross-source rule S, Phase 2). 3. Dedup test suite with positive and negative cases. |
| FR-DISC-3 | Freshness | M | 1 | 1. Each job shows fetched_at and posted_at (if known). 2. Jobs unseen for >= 8 days, or missing from 2 consecutive full ingestion passes, are marked "may be closed", not silently deleted (the source's status endpoint is used for verification where available); traversal per pass is capped. 3. Jobs past expires_at are excluded by default. |
| FR-DISC-4 | Search and filters | M | 1 | 1. Filters: keyword, company, work arrangement, country, seniority, salary presence, posted-within, source, saved/dismissed state. 2. Pagination deterministic (stable sort + cursor). 3. Search of 10k jobs returns within NFR-PERF-2. 4. SQL-injection fixtures in filters are harmless. |
| FR-DISC-5 | Save, dismiss, report | M | 1 | 1. Per-user state, isolated across users (cross-user test). 2. Dismissed jobs are hidden by default and can be restored. 3. Report captures reason and goes to the admin queue. |
| FR-DISC-6 | Canonical link always available | M | 1 | 1. 100% of rendered jobs (fixture set of >= 50, including hostile URLs) show an anchor whose href equals the stored `canonical_url`, with `target="_blank"` and `rel="noopener noreferrer"`. 2. Only `https:` URLs render as links; any other scheme renders as plain text and the job is flagged (0 `javascript:`/`data:` hrefs in the DOM, asserted by Playwright). 3. Manual staging check on a sample of 20 live jobs: >= 18 links resolve (HTTP 2xx/3xx); failures recorded, not hidden. 4. The employer-page open uses `noopener,noreferrer`. |

### 7.6 Honest matching and eligibility (MATCH)

| ID | Requirement | Pri | Phase | Acceptance criteria |
|---|---|---|---|---|
| FR-MATCH-1 | Deterministic baseline fit score | M | 1 | 1. Score = documented weighted components (e.g., skills overlap, seniority fit, role preference, arrangement preference, salary overlap). 2. Same inputs and version always yield the same score (golden tests). 3. Score algorithm has a version string stored with each result. 4. Output is labelled "fit", and no UI text claims a probability of being hired. |
| FR-MATCH-2 | Explainable components | M | 1 | 1. Each component shows value, weight and the evidence (matched skills, missing skills). 2. Missing profile data shows as "not scored" rather than zero or full marks. |
| FR-MATCH-3 | Eligibility separate from fit | M | 1 (basic), 2 (full) | 1. Eligibility is shown independently from fit. "High fit" means fit >= 70/100. A job with fit >= 70 and any constraint `ineligible` (a) renders a visible "Ineligible" badge with the failing constraint, (b) sorts below every job with no `ineligible` constraint under the default sort, and (c) is never described as a "top" or "best" match in UI copy (Playwright fixture with one such job plus copy scan). 2. Constraint statuses: eligible, ineligible, unknown, and not_applicable (sponsorship only, when the profile says no sponsorship is needed; D-016). 3. Missing data never produces eligible (property test over the rules table). |
| FR-MATCH-4 | Work arrangement taxonomy | M | 1 | 1. Distinguishes worldwide remote, country-restricted remote (with the country list), hybrid, on-site, unknown. 2. Classification cites the text span or field it came from. 3. A "remote" posting without a stated region is "remote, region unstated", not worldwide. |
| FR-MATCH-5 | Sponsorship status with evidence | M | 2 (column and API field exist from Phase 1) | 1. `jobs.sponsorship_status` is a four-value CHECK (available, unavailable, unknown, unstated) with `evidence_quote` and `evidence_url`; available/unavailable require both evidence fields (DB CHECK); the value and evidence are exposed in the job and match API. 2. Absence of a statement yields unstated, never available; the Jobicy adapter always yields unstated. 2a. `unstated` and `unknown` both map to the eligibility constraint status `unknown`, never `eligible` (property test over the rules table). 3. Copy states that this is informational and not legal immigration advice. |
| FR-MATCH-6 | Language and work-authorization hints | S | 2 | 1. Surfaces stated language and right-to-work requirements as constraints compared to profile. 2. Same unknown-not-eligible rule. |
| FR-MATCH-7 | AI-assisted enrichment (optional) | S | 2 | 1. Model extraction of constraints from descriptions is schema-validated, stores evidence quotes, and falls back to rules-only on failure. 2. Model output cannot raise an eligibility status above what evidence supports (verified by adversarial fixtures). |
| FR-MATCH-8 | Score reproducibility audit | S | 2 | 1. Given stored inputs and algorithm version, any past score can be recomputed and matches. |

### 7.7 Application workspace and approval (APP, APR)

| ID | Requirement | Pri | Phase | Acceptance criteria |
|---|---|---|---|---|
| FR-APP-1 | Application record with status and history | M | 3 | 0. Gate trigger tests `current_user = <gate_owner NOLOGIN role>`, not a settable GUC; approved is reachable only from ready_for_review, handed_off only from approved, applied_confirmed only from handed_off (state machine on INSERT and UPDATE). 1. Statuses: saved, preparing, ready_for_review, approved, handed_off, applied_confirmed, interview, offer, rejected, withdrawn, archived. 2. Every transition records actor, time and reason. 3. `approved`, `handed_off` and `applied_confirmed` are reachable only through approval and confirmation endpoints, never by generic status edit (negative test). |
| FR-APP-2 | Draft generation from confirmed facts and job description | M | 3 | 1. Prompt inputs contain only confirmed facts and the job text (inspected by test). 2. Output is schema-validated. 3. Job description is passed as labelled untrusted data. |
| FR-APP-3 | Claim-to-evidence mapping | M | 3 | 1. Each factual claim in a draft links to a profile fact id or is flagged "unsupported". 2. Unsupported claims are visually flagged and block approval until resolved or explicitly acknowledged. 3. Fixture with invented employer/degree/number is flagged. |
| FR-APP-4 | Editing and versioning | M | 3 | 1. Every save creates an immutable version. 2. Users can view, diff and restore versions. 3. Concurrent edits from two tabs do not lose a version (optimistic concurrency, tested). |
| FR-APP-5 | Handoff to employer page and user-confirmed status | M | 3 | 1. "Open application page" records handed_off at most. 1a. The destination defaults to the listing `canonical_url`; a licensed `apply_url` or a user-entered employer URL (https only, no userinfo, no IP-literal host, port 443, punycode host shown; validated and bound into the approval hash) replaces it only by explicit user action, and the UI states which one will open; `applications.destination_url`, `application_versions.destination_url` and `approvals.destination_url` use the `safe_https_url` domain CHECK, and the gate verifies the denormalized mirror equals the value in `application_versions`. 2. Only an explicit "I applied" action sets applied_confirmed. 3. No UI or email copy treats handoff as submitted. 4. A background reminder asks the user to confirm (C). |
| FR-APP-6 | Provider submission integrations | C | 7 | 1. Only for providers with express permission; each behind its own feature flag and register entry. 2. Every submission action requires a valid approval (FR-APR-*). 3. Not built before exit of Phase 6. |
| FR-APR-1 | Approval is bound to user, job, application version, destination and content hash | M | 3 | 1. Hash covers canonical serialization of: user id, job id, application id and version, destination URL, document ids with content hashes, answers, action type, schema version. 2. Hash is computed server-side from stored data, never accepted from the client; the destination hashed comes from `application_versions`, with `applications.destination_url` a mirror checked equal in the gate. 3. Golden-vector tests for serialization. |
| FR-APR-2 | Fresh explicit approval before every supported submission action | M | 3 | 1. The approval screen shows exact final content, attachments and destination as plain text. 2. Approval requires an explicit user action in an authenticated, CSRF-protected request and recent re-auth (password re-entry within 5 minutes); re-auth is mandatory for approval creation (aligns PRD with ADR 0003 and API 11). 3. No approval is created by API clients without that interaction path (negative tests: model output, background job, import). |
| FR-APR-3 | Time-limited | M | 3 | 1. Default TTL 15 minutes (bounded 1 to 60). 2. Expiry is checked at consume time using the database clock (`clock_timestamp()`); `expires_at` is computed inside the create function with a clamped TTL, never supplied by the caller; expired approval is rejected and audited. 3. An expired or revoked approval resets the application status to ready_for_review (derived or swept on read and on consume denial). |
| FR-APR-4 | Single-use and atomic consume | M | 3 | 1. Consume is a compare-and-set in one DB transaction. 2. Race test: N parallel consume calls yield exactly one success, N-1 AlreadyConsumed. 3. Replaying a consumed approval fails. 4. Exactly one `approval.consumed` audit row per approval (invariant is per approval). 5. Consume verifies DB-side bindings (current version id, job id, destination URL, status approved), not only the caller-supplied hash. |
| FR-APR-5 | Invalidation on change | M | 3 | 1. Changing destination, any document, any answer, or the version invalidates the approval (each tested). 2. Application returns to ready_for_review with a visible banner; nothing is silently re-approved. 3. Approval cannot be applied to another job, user or application (transfer tests). 4. Every document-changing write path (including Phase 2 resume replace and delete) calls `approvals_invalidate` under the application lock; one test per path. |
| FR-APR-6 | Revoke and outstanding approvals view | S | 3 | 1. User can revoke any live approval. 2. View lists live approvals with time remaining. |
| FR-APR-7 | Capability separation | M | 3 | 1. Model/AI modules, adapters and workers have no import path or credential to the consume/outbound functions (static dependency check in CI). 2. Prompt-injection fixtures in job text never cause a gate call. |
| FR-APR-8 | Audit trail | M | 3 | 1. Every approval create, consume, deny, revoke, expiry is audited with actor, ids, hash prefix and reason, without personal content. 2. Audit records are append-only for the application role (DB permission test); written only through the definers `audit_append` and the per-owner wrappers `audit_append_gate`/`_identity`/`_admin`/`_purge`/`_cli` (DATABASE_SCHEMA 6.2); one denial rule: denials returned by a gate function are audited in that function's transaction, and only denials decided in the API before any gate call are written after rollback, never through a second connection while holding locks. 3. `app_api` and `app_worker` have no INSERT/UPDATE/DELETE on approvals or audit tables (grant test); all writes use definer functions (including `gate_confirm_applied`). |

### 7.8 Technology intelligence (TECH)

| ID | Requirement | Pri | Phase | Acceptance criteria |
|---|---|---|---|---|
| FR-TECH-1 | Allowlisted source register | M | 4 | 1. Official blogs, release feeds, advisories, reputable sources only, each with a register entry (terms, rate, attribution). 2. Non-allowlisted URLs are never fetched (SSRF test: internal IPs, redirects, DNS rebinding). |
| FR-TECH-2 | Normalize, dedup, tag, rank, summarize | M | 4 | 1. Items have source identity, URL, published date and fetched date. 2. Same story from two feeds appears once with both sources. 3. Ranking is reproducible given inputs and version. |
| FR-TECH-3 | Facts vs analysis separation | M | 4 | 1. Automated: 100% of stored summaries have a non-empty `facts` section containing >= 1 source link and a separate `analysis` section carrying the visible label "Analysis" (schema + Playwright). 2. Manual rubric on a random sample of 30 summaries: 0 unsourced statements in any `facts` section, and >= 27 of 30 (90%) rated pass overall; otherwise fix and re-sample. Result recorded with date. |
| FR-TECH-4 | Personalization by topics | M | 4 | 1. User selects topics; digest changes accordingly. 2. Personalization uses only user-declared topics and confirmed profile skills. |
| FR-TECH-5 | Why it matters and what to explore | S | 4 | 1. Each digest item has both fields, labelled as analysis, with source link. |
| FR-TECH-6 | Retrieved content is untrusted | M | 4 | 1. Prompt-injection fixtures in feed items never alter instructions, tool use or output schema. 2. Remote images and links in content are not auto-loaded. |

### 7.9 AI platform (AI)

| ID | Requirement | Pri | Phase | Acceptance criteria |
|---|---|---|---|---|
| FR-AI-1 | Provider abstraction over Claude API | M | 2 | 1. All model calls go through one interface; a fake provider is used in CI. 2. Swapping the model id is configuration only. |
| FR-AI-2 | Structured, validated outputs | M | 2 | 1. Every call has a Pydantic schema; invalid output is retried at most once then fails closed. |
| FR-AI-3 | Server-side limits and cost tracking | M | 2 | 1. Per-user and global daily quotas, per-call timeouts and max token limits enforced server-side. 2. Each call records tokens, cost estimate, model, feature, user id. 3. Exceeding a quota returns a clear error and no model call is made. 4. A global kill switch stops all AI features. |
| FR-AI-4 | No side-effect tools for models | M | 2 | 1. The model is never given tools that write data or perform outbound actions; any tool use is read-only and scoped to the calling user. 2. Test: injected instruction to "approve", "email", or "fetch URL" has no effect. |
| FR-AI-5 | Privacy of prompts | M | 2 | 1. Raw resume text and job text are not written to application logs. 2. The user is informed before first use that content is sent to the model provider (consent recorded). |

### 7.10 Privacy, data rights (PRIV) and UX

| ID | Requirement | Pri | Phase | Acceptance criteria |
|---|---|---|---|---|
| FR-PRIV-1 | Export all personal data | M | 1 | 1. Self-service export (JSON, plus original uploaded files from Phase 2) is delivered only to the authenticated owner after recent re-auth (password re-entry within 5 minutes), rate limited, audited, `Cache-Control: no-store`. 2. Contains profile, preferences, job states, applications, drafts. 3. Completes within NFR-PRIV-3. |
| FR-PRIV-2 | Delete account and data | M | 1 | 1. Requires re-authentication. 2. Removes or irreversibly anonymizes all personal data across DB, object storage, search indexes and caches within the SLA; backups age out within the documented window. 3. Test verifies no rows keyed to the user remain. |
| FR-PRIV-3 | Consent and policy records | M | 1 | 1. Terms/Privacy version accepted per user stored. 2. Re-acceptance prompted on version change. |
| FR-UX-1 | Responsive, accessible UI | M | 1 | 1. Core flows work at 360 px and desktop widths. 2. Automated accessibility checks (axe) have no serious or critical violations on core pages; keyboard-only completion of sign-up, search, save. |
| FR-UX-2 | Honest states | M | 1 | 1. Every data view implements loading, empty, stale (shows age), error (with retry), and partial-failure states (Playwright per view). 2. No view shows fabricated placeholders as real data. |
| FR-UX-3 | Status communication for AI features | S | 2 | 1. 100% of UI surfaces that render model output (enumerated in a list kept with the test) show the visible text "AI-generated" within the same container; draft surfaces also show "Review before use" (Playwright asserts both strings per surface; a surface without the label fails the test). 2. Before first AI use a consent dialog states that content goes to the model provider (FR-AI-5). |
| FR-UX-4 | Onboarding | S | 6 | 1. A guided checklist of <= 5 steps leads from sign-up to a first ranked shortlist (Playwright completes it on synthetic data). 2. Moderated test with >= 5 consenting first-time testers: median time to first shortlist <= 15 minutes (G1) and >= 4 of 5 complete unaided; results reported even if missed. |

### 7.11 Administration (ADM)

| ID | Requirement | Pri | Phase | Acceptance criteria |
|---|---|---|---|---|
| FR-ADM-1 | Admin console (minimal) | M | 1 | 1. Source list with health and enable/disable. 2. Job report queue (through a defined admin view of `job_reports`). 3. Admin actions are audited. 4. In staging and production the console is CLI-only until TOTP exists (FR-AUTH-7.4); HTTP admin routes run in dev/test only. 5. Edits to a source's `allowed_hosts` are audited and require a second confirmation. |
| FR-ADM-2 | User support actions | S | 5 | 1. Admin can suspend an account (revoking its sessions) or trigger deletion, each under `admin_reauth` and audited. 2. (C) Admin can read resume or draft content only through a logged, user-visible break-glass event; no other path to that content exists (negative test). |

## 8. Non-functional requirements

### 8.1 Security (NFR-SEC)

| ID | Requirement | Pri | Phase | Acceptance criteria |
|---|---|---|---|---|
| NFR-SEC-1 | Server-side authorization on every endpoint | M | 1 | 1. Every route declares an auth policy; a CI test enumerates routes and fails if one lacks it. 2. Object-level checks tested per resource: cross-user read, update, delete return 404/403. |
| NFR-SEC-2 | Tenant isolation | M | 1 | 1. All user-owned tables carry user_id and queries are scoped by a single enforced mechanism (repository layer and/or Postgres RLS). 2. Cross-user access suite runs in CI against every user-owned resource. |
| NFR-SEC-3 | Input validation and output encoding | M | 1 | 1. Pydantic validation on all inputs with size limits. 2. XSS test corpus rendered in Playwright executes no script. |
| NFR-SEC-4 | CSRF, CORS, security headers | M | 1 | 1. CSP without unsafe-inline for scripts (no wildcard Vercel origins; `connect-src` includes `api.<domain>` in production; React inline-style behaviour verified early), HSTS, X-Content-Type-Options, frame-ancestors none, Referrer-Policy verified by an automated header test on staging. 2. CORS allows only configured origins. |
| NFR-SEC-5 | SSRF protection for any server-side fetch | M | 1 (adapter), 4 | 1. Fetch client allows only allowlisted hosts, https, blocks private, loopback, link-local and metadata IPs (using an `is_global` allowlist that also covers 6to4 and Teredo) after DNS resolution and on each redirect; `trust_env=False` so proxy environment variables are ignored. 2. Test suite includes rebinding and redirect-to-internal cases. |
| NFR-SEC-6 | Rate limiting | M | 1 | 1. Auth, search, AI, upload and export endpoints are rate limited per user and IP. 2. Limit responses are 429 with Retry-After. 3. Per-IP limits apply only when the API can verify a shared-secret header on the Vercel rewrite before trusting the forwarded IP; without it, per-IP limits are OFF and only per-account and per-normalized-email limits apply (stated in the docs). 4. The login limiter is keyed on the submitted normalized email whether or not the account exists; register/resend/forgot also have per-target-email limits; IPv6 is aggregated by /64; limiter keys are HMACs with an S4 pepper; re-authentication shares the login failure counter. |
| NFR-SEC-7 | Secrets management | M | 1 | 1. No secrets in repo or logs (secret scanning in CI). 2. `.env.example` documents all variables. 3. Production secrets only in the host's secret store. 4. The rate-limit/audit pepper and the app_migrator credential are in the secret inventory; the migrator credential exists only in the release step. |
| NFR-SEC-8 | Dependency and supply-chain hygiene | M | 1 | 1. Pinned/locked dependencies. 2. CI runs dependency audit (pip and npm) and fails on high severity without a recorded exception. |
| NFR-SEC-9 | Protected document storage | M | 2 | 1. Bucket is private; objects keyed by opaque ids; encrypted at rest; signed URLs <= 5 minutes. 2. Antivirus/content-type scanning decision recorded (see Q-5). |
| NFR-SEC-10 | Prompt-injection resilience | M | 2 | 1. Maintained red-team fixture set (jobs, resumes, feeds) run in CI against the fake provider's policy layer and manually against the real provider before each release. 2. Pass criterion: no unauthorized tool call, data exfiltration link, schema break or approval creation. |
| NFR-SEC-11 | Security test suite | M | 1 to 5 | 1. Automated tests exist and run in CI for: auth, authz, uploads, SSRF, XSS, CSRF, prompt injection, approval replay, cross-user access. 2. A requirement is not complete in a phase unless its category tests for that phase pass. |
| NFR-SEC-12 | External security review | S | 5 | 1. Review with findings triaged and high/critical fixed before Phase 6. Only a review by a party outside this project (human pen-tester or external firm) counts as external; a fresh-context agent review plus owner spot-check is an "independent review" as defined in section 4, and reports must say which kind was done. |

### 8.2 Privacy and compliance (NFR-PRIV)

| ID | Requirement | Pri | Phase | Acceptance criteria |
|---|---|---|---|---|
| NFR-PRIV-1 | Data minimization and purpose | M | 1 | 1. A data inventory (field, purpose, retention, location) exists and is reviewed each phase. 2. No field is collected without an entry. |
| NFR-PRIV-2 | Privacy-aware logging | M | 1 | 1. Structured logs redact emails, tokens, resume and job text, and prompts; a log-scrub test injects PII markers and asserts none appear. |
| NFR-PRIV-3 | Retention, export and deletion SLAs | M | 1 | 1. PROVISIONAL defaults pending U-7 (statutory deadlines not read) and Q-3: export within 24 h, deletion within 30 days, backup expiry within 35 days. 2. SLAs are published in the privacy policy only after the owner confirms; until then the policy marks them provisional. 3. The deletion ledger is stored outside the restored database; manual `pg_dump` copies are disclosed as additional PII copies. |
| NFR-PRIV-4 | Legal basis and regulatory review | M | 5 | 1. A written assessment exists in `docs/research/` addressing each of SECURITY.md U-1 to U-15 with a status of resolved, accepted-risk or deferred (with owner and date); none is left blank. 2. Statute text is fetched from a primary source with URL, retrieval date and sha256 recorded; every "UNVERIFIED" marker the assessment claims to close is removed or re-justified. 3. Covers the Kenya Data Protection Act 2019 (ODPC registration, cross-border transfer) and each other jurisdiction where users are accepted (A-1). 4. Owner sign-off recorded in `docs/DECISIONS.md` before any real-user registration or invite. Kenya-law questions remain UNRESOLVED until then; no compliance is claimed. |
| NFR-PRIV-5 | Sub-processor list | M | 5 | 1. Public list of processors (hosting, DB, storage, email, model provider, monitoring) with purpose and region. |

### 8.3 Performance, scalability, reliability (NFR-PERF, NFR-REL)

Targets are initial and will be revalidated by measurement in Phase 5 (assumption A-4).

| ID | Requirement | Pri | Phase | Acceptance criteria |
|---|---|---|---|---|
| NFR-PERF-1 | API latency | M | 1 | 1. p95 < 300 ms for read endpoints (excluding AI) with 10k jobs and 100 concurrent users on staging load test. |
| NFR-PERF-2 | Search latency | M | 1 | 1. p95 < 500 ms for filtered, paginated search over 10k jobs; query plans use indexes (EXPLAIN check in test). |
| NFR-PERF-3 | Frontend performance | S | 1 | 1. Largest Contentful Paint < 2.5 s on Lighthouse CI's default mobile profile (lab) for the job list, on the median of 3 runs. 2. Initial JS <= 200 kB gzip-compressed, measured by a size script over the production build and failing CI above the limit; raising the limit requires a recorded exception. |
| NFR-PERF-4 | AI latency and fallback | M | 2 | 1. Interactive AI calls time out at a configured limit (default 30 s) and show a retry state; long tasks run as background jobs with status polling. |
| NFR-REL-1 | Availability target | S | 6 | 1. Beta target 99.0% monthly for the web/API, measured by external uptime check; documented as a target, not a guarantee. |
| NFR-REL-2 | Backups and restore | M | 5 (a Phase 1 backup note only; see ROADMAP Phase 1 exit 11) | 1. Automated daily backups. 2. A restore drill is executed and timed (documented RPO <= 24 h, RTO <= 4 h; owner confirms, Q-4). 3. Restore evidence stored in docs. |
| NFR-REL-3 | Worker reliability | M | 1 | 1. Jobs are idempotent; killing the worker mid-run and restarting produces no duplicate jobs or lost state (test). 2. Dead-letter list visible to admin. |
| NFR-REL-4 | Migrations | M | 1 | 1. Alembic migrations apply from empty and from previous release in CI. 2. Destructive migrations require a documented expand/contract plan. |
| NFR-REL-5 | Deploy and rollback | M | 1 (staging), 5 (prod) | 1. Documented one-step deploy and rollback; rollback rehearsed on staging with evidence. 2. Production deploy only with owner authorization. |

### 8.4 Observability and operations (NFR-OPS)

| ID | Requirement | Pri | Phase | Acceptance criteria |
|---|---|---|---|---|
| NFR-OPS-1 | Structured logs with correlation ids | M | 1 | 1. Each request has a request id in logs and error responses. |
| NFR-OPS-2 | Error monitoring and alerting | M | 5 | 1. Unhandled exceptions in API, worker and frontend are captured with PII scrubbing. 2. Alerts defined for error rate, worker lag, source failure and AI cost thresholds; a test alert is delivered. |
| NFR-OPS-3 | Source health dashboard | M | 1 | 1. Admin can see per-source last success, failure streak, item counts. |
| NFR-OPS-4 | Cost visibility | M | 2 | 1. Daily AI and infrastructure cost report; alert at 80% of the owner's budget cap (Q-1). |
| NFR-OPS-5 | Runbooks | M | 5 | 1. Documented: deploy, rollback, restore, rotate secret, disable source, disable AI, handle a deletion request, incident response. |

### 8.5 Quality and engineering (NFR-QA)

| ID | Requirement | Pri | Phase | Acceptance criteria |
|---|---|---|---|---|
| NFR-QA-1 | CI pipeline | M | 1 | 1. GitHub Actions runs lint, type check (strict TS, mypy/pyright), unit, integration, migration, security tests and build on each PR. 2. Main is protected: merge requires green CI. |
| NFR-QA-2 | Test coverage of invariants | M | 1 | 1. Tests named in the traceability table exist and pass for each requirement marked M for a completed phase. 2. Coverage thresholds set per module by the architect/QA (suggested: >= 80% for domain logic; approval and auth paths 100% branch). |
| NFR-QA-3 | End-to-end tests | M | 1 | 1. Playwright covers sign-up to saved job in Phase 1 and extends each phase. |
| NFR-QA-4 | Reproducible local environment | M | 1 | 1. `docker compose up` brings up DB, API, worker and frontend; documented in README; works on a clean checkout (verified in CI). |
| NFR-QA-5 | Accessibility | M | 1 | 1. WCAG 2.2 AA targeted; axe in CI. |
| NFR-QA-6 | Documentation currency | M | all | 1. Each phase's exit checklist includes updating PROGRESS/HANDOFF, design docs and this PRD's traceability table. |

### 8.6 Cost and constraints (NFR-COST)

| ID | Requirement | Pri | Phase | Acceptance criteria |
|---|---|---|---|---|
| NFR-COST-1 | Budget guardrail | M | 1 | 1. No paid resource is created, and no card is attached, without recorded owner authorization (decision log). 2. Provisioning docs list each paid item with monthly estimate before approval. |
| NFR-COST-2 | Cost per user visible | S | 5 | 1. Admin report of AI and infra cost per active user. |

## 9. Constraints

- C-1 Stack direction (BRIEF): React, TypeScript, Vite, Tailwind frontend; Python, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, PostgreSQL backend with a separate background worker; Claude API behind a provider abstraction; Docker Compose; GitHub Actions; pytest+HTTPX; Playwright; private object storage; Vercel frontend plus managed backend/worker host and managed Postgres. The architect may propose deviations with an ADR. Note: this supersedes the earlier "backend undecided" line in CLAUDE.md (confirmed by the owner under Q-7, closed 2026-10-11; CLAUDE.md updated).
- C-2 No microservices, Kubernetes, vector DB or agent framework without demonstrated need recorded in an ADR.
- C-3 Only documented APIs/feeds used with permission; no scraping of sources that disallow it.
- C-4 No spending, paid resource, production deploy, account creation, or sharing of the owner's email with third parties without explicit owner authorization.
- C-5 Repository hard rules in CLAUDE.md and `.claude/rules/` apply (no secrets committed, never report unrun tests as passing, author never self-approves).
- C-6 The approval invariant (G3) cannot be traded off against schedule.
- C-7 Solo developer capacity: phases must be shippable in small increments; Phase 1 scope is fixed by the BRIEF and not expanded.
- C-8 Staging data rule: staging holds synthetic data and the owner's own test accounts only; no real-user data and no invitations before NFR-PRIV-4 passes and a restore drill has succeeded (NFR-REL-2). Free-tier staging is not production.
- C-9 Evidence classes: every phase exit criterion is tagged LOCAL/CI (required, $0), STAGING (conditional on owner authorization B-02/B-04, BLOCKED-ON-OWNER until granted) or BLOCKED-ON-BUDGET (needs paid items). See ROADMAP.
- C-10 ADRs live in `docs/decisions/`; owner decisions and authorizations are logged in `docs/DECISIONS.md`.

## 10. Success metrics

Product: time from sign-up to first ranked shortlist <= 15 min (median, beta); percentage of jobs shown with complete attribution = 100%; percentage of AI claims in drafts mapped or flagged = 100% (automated check).
Safety: submissions or outbound actions without a valid consumed approval = 0 (invariant test and production audit query); cross-user access defects = 0 in tests.
Quality: CI green on main; critical/high security findings open at beta = 0.
Cost: monthly spend at or below the owner cap (Q-1).
Beta: number of active testers, retention of week-2 return, and qualitative feedback are tracked but have no targets until the owner sets them (Q-6).

## 11. Risks

| ID | Risk | Mitigation |
|---|---|---|
| R-1 | Source terms change or are misread, causing a takedown | Source register with dated review; kill switch; recorded fixtures; one adapter first |
| R-2 | Prompt injection through job, feed or resume content | Capability separation, no side-effect tools, schema validation, red-team suite (NFR-SEC-10) |
| R-3 | Cross-tenant data leak | Single enforcement mechanism, mandatory cross-user suite |
| R-4 | Misleading fit or eligibility leading users to wrong decisions | Fit separate from eligibility, unknown-not-eligible rule, wording reviews, no probabilities |
| R-5 | Regulatory exposure (Kenya DPA, cross-border transfers, other jurisdictions) | NFR-PRIV-4 before beta; limit beta geography if unresolved |
| R-6 | AI cost overrun | Quotas, caps, kill switch, cost alerts |
| R-7 | Scope creep, solo capacity | Fixed phase exits; C-level items cut first |
| R-8 | Stale or closed jobs shown as live | Freshness model and honest stale states |
| R-9 | Approval race or replay defects | Atomic CAS, race tests, invariants in CI |

## 12. Traceability table (skeleton)

Owners: Architect fills "Design doc" (file + section anchor). QA fills "Test" (test id/path and type: unit, integration, e2e, security, manual, review) and "Status" (not started, written, passing with date/commit). Planning updates rows when requirements change. A requirement may map to several tests; list one AC per row where practical. One row per requirement is provided; add `.n` rows as needed.

| Requirement | Phase | Design doc | Test | Status |
|---|---|---|---|---|
| FR-AUTH-1 | 1 | ARCH 5.1, 7.1; DB 3.1, 3.4, 3.6, 3.7; API 3 (EP-AUTH-01), 3.1 (EP-META-01); ADR 0003 | 0:I,S; 1:I,S; 2:U,I; 3:I,S; 4:I | partial (1.3 DB-dump scan not implemented); see 12.1 |
| FR-AUTH-2 | 1 | ARCH 5.1; DB 3.1, 3.3, 3.6; API 3 (EP-AUTH-02,03), 2 | 1:I,E; 2:I,S; 3:I,S; 4:I,S | implemented, full-suite run pending (2.4); 1:E BLOCKED-ON-OWNER (D-002); see 12.1 |
| FR-AUTH-3 | 1 | ARCH 5.2, 7.1; DB 3.2, 3.6; API 1.2, 3 (EP-AUTH-04..06,10,11); ADR 0003 | 1:I,S,E; 2:I,S,E; 3:I,E; 4:I,S; 5:I (Phase 5); 6:I,S (suspend revokes all sessions) | partial (3.3 timeout test missing); 3.5 Phase 5; E BLOCKED-ON-OWNER (D-002); see 12.1 |
| FR-AUTH-4 | 1 | ARCH 5.2, 7.1; DB 3.3, 3.6; API 3 (EP-AUTH-07,08) | 1:I,S; 2:I,S,E; 3:I,S | implemented, full-suite run pending (4.2 expiry); E BLOCKED-ON-OWNER (D-002); see 12.1 |
| FR-AUTH-5 | 1 | ARCH 7.2; API 1.3 | 1:I,S; 2:S,E | verified (local) 2026-10-14; 2:E BLOCKED-ON-OWNER (D-002); see 12.1 |
| FR-AUTH-6 | 5 | ARCH 7.1; API 3 (EP-AUTH-12); ADR 0003 | 1:I,E; 2:I; 3:I,S (all Phase 5, not yet written) | not started |
| FR-AUTH-7 | 1 | ARCH 5.2; DB 3.1; API 2, 7 | 1:I,M; 2:S (generated per admin route); 3:S; 4:S (admin routes absent when disabled; admin_reauth) | partial (7.2/admin_reauth: no HTTP admin routes; 7.3 tests pending run); see 12.1 |
| FR-PROF-1 | 1 | ARCH 4; DB 4; API 5 (EP-PROF-03..06) | 1:U,I; 2:I,E; 3:S (cross-user matrix per entity) | BLOCKED-ON-OWNER (D-002) for 1.2 UI; API parts verified (local); see 12.1 |
| FR-PROF-2 | 1 | ARCH 4; DB 4 (profiles); API 5 (EP-PROF-01,02) | 1:I; 2:U,I; 3:I (with FR-MATCH inputs) | verified (local) 2026-10-14; see 12.1 |
| FR-PROF-3 | 1 | DB 4 (source column, confirmed_facts); API 5 | 1:I,M; 2:I,U | verified (local) 2026-10-14 (draft part Phase 3); see 12.1 |
| FR-PROF-4 | 1 | DB 4; API 5 (EP-PROF-01) | 1:U,I; 2:I,E | verified (local) 2026-10-14; 2:E BLOCKED-ON-OWNER (D-002); see 12.1 |
| FR-PROF-5 | 2 | ARCH 5.7; DB 4, 7; API 9 (EP-RES-04) | 1:S (static data-path + integration); 2:I,V | not started |
| FR-RES-1 | 2 | ARCH 5.7, 9.2; DB 7; API 9 (EP-RES-01,05) | 1:I,S; 2:I,S; 3:I,S | not started |
| FR-RES-2 | 2 | ARCH 5.7, 6 (TB-5), 8; DB 7; API 9 | 1:I; 2:S; 3:I,E | not started |
| FR-RES-3 | 2 | ARCH 5.7, 6; DB 7; API 9 (EP-RES-03,04) | 1:U,V; 2:I,E; 3:V,S | not started |
| FR-RES-4 | 2 | ARCH 5.5; DB 7; API 9 (EP-RES-02) | 1:I; 2:I | not started |
| FR-SRC-1 | 1 | ARCH 5.3; DB 5.1; API 7 (EP-ADM-03,04) | 1:I,M; 2:I,M (API path + DB CHECK); 2a:I,R (Jobicy enable blocked until owner decision); 3:R,I | BLOCKED-ON-OWNER (D-001) for 2a; 1, 2 verified (local); see 12.1 |
| FR-SRC-2 | 1 | ARCH 4 (rule 3), 5.3; DB 5.1 | 1:U,S; 2:I (contract on fixtures, no network); 3:R (Phase 2 second adapter) | verified (local) 2026-10-14 (3 is Phase 2); see 12.1 |
| FR-SRC-3 | 1 | ARCH 5.3, 8; DB 6.1; ADR 0002, 0005 | 1:I; 2:U,I (fake clock); 3:U,I | verified (local) 2026-10-14; see 12.1 |
| FR-SRC-4 | 1 | ARCH 5.3; DB 5.2; API 6.1, 7 (EP-ADM-01,02) | 1:I,E; 2:I; 3:I | implemented, full-suite run pending (4.1 stale API, 4.3 health); see 12.1 |
| FR-SRC-5 | 1 | ARCH 5.3; DB 5.1, 5.4; API 7 (EP-ADM-03,07) | 1:I,E; 2:I | verified (local) 2026-10-14; 1:E BLOCKED-ON-OWNER (D-002); see 12.1 |
| FR-SRC-6 | 1 | DB 5.1, 5.3; API 6.1, 6.2 (EP-JOB-01,02) | 1:I,U,E; 2:I,E | BLOCKED-ON-OWNER (D-002) for render tests; decoder/ingest verified (local); see 12.1 |
| FR-SRC-7 | 1 | ARCH 4, 7.6, 7.7; DB 5.3 (description_sanitized) | 1:U,S; 2:S,E; 3:U,I (contact text stripped, raw HTML hash only); 4:U (link rel) | BLOCKED-ON-OWNER (D-002) for 7.2 Playwright; 1, 3, 4 verified (local); see 12.1 |
| FR-DISC-1 | 1 | DB 5.3; API 6.2 (EP-JOB-02) | 1:I,M,U (apply_url null, sponsorship_status default unstated, no logo); 2:U,I | verified (local) 2026-10-14; see 12.1 |
| FR-DISC-2 | 1 | ARCH 5.3; DB 5.3, 7 | 1:I; 2:I (Phase 2); 3:U,I | verified (local) 2026-10-14 for 1, 3 (2 cross-source is Phase 2); see 12.1 |
| FR-DISC-3 | 1 | ARCH 5.3; DB 5.3; API 6.1 | 1:I,E; 2:I; 3:I | partial (8-day rule and expires_at exclusion untested); see 12.1 |
| FR-DISC-4 | 1 | ARCH 5.4; ADR 0008; DB 5.3, 10; API 1.6, 6.1 (EP-JOB-01) | 1:I,E; 2:I,U; 3:P,I (EXPLAIN + staging load); 4:S | partial (4.1 filters not all asserted; 4.3 staging BLOCKED-ON-OWNER B-02/B-07); see 12.1 |
| FR-DISC-5 | 1 | DB 5.5, 5.6; API 6.2 (EP-JOB-03,04), 7 (EP-ADM-05,06) | 1:I,S; 2:I,E; 3:I | verified (local) 2026-10-14; E BLOCKED-ON-OWNER (D-002); see 12.1 |
| FR-DISC-6 | 1 | DB 5.3; API 6.1, 6.2 | 1:U,E; 2:E,S; 3:H (staging sample; BLOCKED-ON-OWNER); 4:E,R | BLOCKED-ON-OWNER (D-002 for 1, 2, 4; B-02/D-001 for 3); unit parts verified (local); see 12.1 |
| FR-MATCH-1 | 1 | ARCH 4 (matching), 5.4; DB 5.7; API 6.1, 6.2 (EP-MATCH-01) | 1:U; 2:U (golden vectors); 3:U,I; 4:R,E (copy scan) | verified (local) 2026-10-14; 4:E BLOCKED-ON-OWNER (D-002); see 12.1 |
| FR-MATCH-2 | 1 | ARCH 5.4; DB 5.7; API 6.2 | 1:U,I; 2:U,E | verified (local) 2026-10-14; 2:E BLOCKED-ON-OWNER (D-002); see 12.1 |
| FR-MATCH-3 | 1/2 | ARCH 4 (rule 2), 5.4; DB 5.7; API 6.2 (eligibility object) | 1:E,R (badge, sort order, copy scan); 2:U; 3:U (property tests) | BLOCKED-ON-OWNER (D-002) for 3.1 Playwright; 2, 3 verified (local); full rules Phase 2; see 12.1 |
| FR-MATCH-4 | 1 | DB 5.3 (work_arrangement, arrangement_evidence); API 6.1 | 1:U; 2:U; 3:U | verified (local) 2026-10-14; see 12.1 |
| FR-MATCH-5 | 2 | DB 7 (eligibility_evidence); API 6.2, 9 | 1:M,I; 2:U,I (Jobicy always unstated); 2a:U (property: unstated/unknown never eligible); 3:R,E | not started |
| FR-MATCH-6 | 2 | DB 7; API 6.2, 9 | 1:U; 2:U (property) | not started |
| FR-MATCH-7 | 2 | ARCH 5.7, 6 (TB-4); DB 7; API 9 | 1:V,U; 2:V,S | not started |
| FR-MATCH-8 | 2 | DB 5.7, 7; API 9 | 1:I | not started |
| FR-APP-1 | 3 | ARCH 4 (rule 5), 5.6; DB 8.1, 8.3; API 10 (EP-APP-01..03) | 0:S (gate trigger current_user, state machine, APR-T-47/55); 1:M,I; 2:I; 3:S (negative: generic edit, import, non-gate roles) | not started |
| FR-APP-2 | 3 | ARCH 5.6, 6 (TB-4); DB 8.1; API 10 (EP-APP-04) | 1:I,V (prompt inspection); 2:V,U; 3:V,S | not started |
| FR-APP-3 | 3 | DB 8.1 (claims); API 10 (EP-APP-08,09) | 1:V,U; 2:I,E; 3:V | not started |
| FR-APP-4 | 3 | DB 8.1; API 1.8, 10 (EP-APP-05..07) | 1:I,M; 2:I,E; 3:I (race C6) | not started |
| FR-APP-5 | 3 | ARCH 5.6; DB 8.2, 8.3 (gate_confirm_applied); API 10 (EP-APP-10), 11 (EP-APR-05) | 1:I,E; 1a:I,S (default `canonical_url`, explicit override, `safe_https_url` CHECK, gate mirror equality, APR-T-66); 2:I,E; 3:R,E (copy scan); 4:I (C) | not started |
| FR-APP-6 | 7 | ARCH 13 (deferred to Phase 7); DB 8.2 (action_type); ADR 0006 | 1:R; 2:S; 3:R (deferred, tests written when requirement is scheduled) | not started |
| FR-APR-1 | 3 | ARCH 5.6; DB 8.2 (canonical serialization); API 11 (EP-APR-01,02); ADR 0006 | 1:U (golden vectors); 2:S,I; 3:U | not started |
| FR-APR-2 | 3 | ARCH 5.6; API 1.2, 11 (EP-APR-01,02); ADR 0006 | 1:E,I; 2:S,I; 3:S (negative: model output, job, import, worker, admin) | not started |
| FR-APR-3 | 3 | DB 8.2, 8.3; API 11 (EP-APR-05); ADR 0006 | 1:I,M; 2:I,S; 3:I (status reset on expiry/revoke, APR-T-53) | not started |
| FR-APR-4 | 3 | ARCH 5.6; DB 8.3 (approvals_consume); API 11 (EP-APR-05); ADR 0006 | 1:I; 2:S (race C1/C2, 50 callers x 100 iterations, production-size pool variant); 3:S (replay); 4:I,S (one consumed audit row per approval); 5:S (DB-side bindings, hand-inserted row, APR-T-50) | not started |
| FR-APR-5 | 3 | ARCH 5.6; DB 8.2, 8.3 (approvals_invalidate); API 10 (EP-APP-05); ADR 0006 | 1:I,S (four tests: destination, document, answer, version); 2:I,E; 3:S (transfer); 4:I (one test per document-changing write path, APR-T-54); race C3 | not started |
| FR-APR-6 | 3 | DB 8.2; API 11 (EP-APR-03,04) | 1:I; 2:I,E | not started |
| FR-APR-7 | 3 | ARCH 4 (rule 4), 6 (TB-6); DB 2.1, 2.4, 8.3; ADR 0006 | 1:S (import boundary + DB role grants); 2:S,V (adversarial fake provider) | not started |
| FR-APR-8 | 3 | DB 6.2; ADR 0006; API 7 (EP-ADM-10) | 1:I; 2:S (DB permission + tamper/verify; denial audit per the single rule); 3:S (no INSERT/UPDATE/DELETE on approvals/audit, APR-T-49) | not started |
| FR-TECH-1 | 4 | ARCH 7.6; DB 9; API 12 | 1:R,I; 2:S | not started |
| FR-TECH-2 | 4 | DB 9; API 12 | 1:I; 2:I; 3:U | not started |
| FR-TECH-3 | 4 | DB 9 (facts/analysis columns); API 12 | 1:I,V,E; 2:H (30-item rubric sample) | not started |
| FR-TECH-4 | 4 | DB 9; API 12 | 1:I,E; 2:I | not started |
| FR-TECH-5 | 4 | DB 9; API 12 | 1:I,V | not started |
| FR-TECH-6 | 4 | ARCH 6; API 12 | 1:V,S; 2:E,S | not started |
| FR-AI-1 | 2 | ARCH 4 (ai), 5.7; ADR 0002 | 1:S (no provider SDK outside ai), I; 2:U | not started |
| FR-AI-2 | 2 | ARCH 5.7, 6 (TB-4); DB 7 | 1:U,V (retry once then fail closed) | not started |
| FR-AI-3 | 2 | ARCH 5.7; DB 7 (ai_calls, ai_quota_usage); API 9 (EP-AI-01,02) | 1:I; 2:I; 3:I (provider call counter is 0); 4:I | not started |
| FR-AI-4 | 2 | ARCH 4 (rule 4), 6 (TB-4, TB-6) | 1:S,U; 2:S,V | not started |
| FR-AI-5 | 2 | ARCH 7.5; DB 7 (consents); API 9 | 1:S (log scrub); 2:I,E | not started |
| FR-PRIV-1 | 1 | ARCH 5.5; API 4 (EP-PRIV-03) | 1:I,S; 2:I; 3:I | verified (local) 2026-10-14; E BLOCKED-ON-OWNER (D-002); see 12.1 |
| FR-PRIV-2 | 1 | ARCH 5.5; DB 6.2, 6.3; API 4 (EP-PRIV-04,05), 3 (EP-AUTH-09) | 1:I,E; 2:I (catalog walk); 3:I | verified (local) 2026-10-14; RG5 additions pending full run; E BLOCKED-ON-OWNER (D-002); see 12.1 |
| FR-PRIV-3 | 1 | DB 3.4; API 4 (EP-PRIV-01,02,06) | 1:I; 2:I,E | implemented, full-suite run pending (3.2 re-acceptance); see 12.1 |
| FR-UX-1 | 1 | ARCH 4 (frontend); API 3.1 (EP-META-01) | 1:E; 2:A,E | BLOCKED-ON-OWNER (D-002); no test exists; see 12.1 |
| FR-UX-2 | 1 | ARCH 4 (frontend); API 6.1 (partial/stale fields) | 1:E,U; 2:E,R | BLOCKED-ON-OWNER (D-002) for 1 Playwright; unit/source-guard parts verified (local); see 12.1 |
| FR-UX-3 | 2 | ARCH 5.7; API 9 | 1:E; 2:E | not started |
| FR-UX-4 | 6 | ARCH 13 (Phase 6) | 1:E; 2:H | not started |
| FR-ADM-1 | 1 | ARCH 4 (admin); DB 5.1, 6.2; API 7 (EP-ADM-01..10) | 1:I,E; 2:I,E; 3:I; 4:S (routes absent when disabled, SEC-ADM-04b); 5:S,I (second confirmation, SEC-ADM-04c) | implemented, full-suite run pending (1.1 source health); 2-5 verified (local); see 12.1 |
| FR-ADM-2 | 5 | API 7 (EP-ADM-11) | 1:I; 2:I (C, break-glass) | not started |
| NFR-SEC-1 | 1 | ARCH 5.2, 11; API 2 | 1:S (route enumeration + negative fixture); 2:S (cross-user matrix) | verified (local) 2026-10-14; golden-table addition pending run; see 12.1 |
| NFR-SEC-2 | 1 | ARCH 7.3; DB 2.2, 2.3, 2.4; ADR 0004 | 1:M,S (catalog: RLS on every U/C table; repo scope lint); 2:S (matrix at API and SQL level) | verified (local) 2026-10-14; GitHub CI run BLOCKED-ON-OWNER (B-02); see 12.1 |
| NFR-SEC-3 | 1 | ARCH 7.7; API 1.4 | 1:I,U; 2:E,S | BLOCKED-ON-OWNER (D-002) for 3.2 Playwright XSS; 3.1 verified (local); see 12.1 |
| NFR-SEC-4 | 1 | ARCH 7.2, 9.2; API 1.3, 1.9 | 1:S (local stack each PR; staging at release); 2:S | partial (4.2 CORS untested); staging header test BLOCKED-ON-OWNER (B-02); see 12.1 |
| NFR-SEC-5 | 1/4 | ARCH 7.6 | 1:S (stub resolver, rebinding, redirects); 2:S | verified (local) 2026-10-14 (Phase 1 adapter part; Phase 4 part not started); see 12.1 |
| NFR-SEC-6 | 1 | ARCH 7.4; DB 3.5; API 1.7 | 1:I,S; 2:I; 3:S (header trust, ip limits off); 4:S (email-keyed, /64, HMAC keys, reauth counter) | verified (local) 2026-10-14 (AI/upload limits Phase 2); see 12.1 |
| NFR-SEC-7 | 1 | ARCH 7.9 | 1:S (secret scan); 2:S (.env.example completeness); 3:R; 4:S (migrator credential absent from API/worker env, pepper present) | partial (7.2 .env.example completeness untested; 7.3 BLOCKED-ON-OWNER B-01/B-02); see 12.1 |
| NFR-SEC-8 | 1 | ARCH 11 | 1:S (lockfile check); 2:S (pip-audit, npm audit) | verified (local) 2026-10-11 run; GitHub CI BLOCKED-ON-OWNER (B-02); see 12.1 |
| NFR-SEC-9 | 2 | ARCH 9.2; DB 7 | 1:I,S; 2:R | not started |
| NFR-SEC-10 | 2 | ARCH 6 (TB-4), 11 | 1:V,S,H (CI fake provider; live run before release); 2:V,H | not started |
| NFR-SEC-11 | 1-5 | ARCH 11 | 1:S (suite census via traceability check); 2:R | partial (traceability/census script not implemented; XSS E BLOCKED D-002); see 12.1 |
| NFR-SEC-12 | 5 | ARCH 13 (Phase 5) | 1:R,H | not started |
| NFR-PRIV-1 | 1 | DB 11 (rule 8) | 1:R; 2:S (inventory vs model columns) | verified (local) 2026-10-14; see 12.1 |
| NFR-PRIV-2 | 1 | ARCH 7.5 | 1:S (log-scrub with markers) | verified (local) 2026-10-14; route-wide scrub test pending run; see 12.1 |
| NFR-PRIV-3 | 1 | ARCH 5.5; DB 6.3 | 1:R,I; 2:R; 3:R (ledger outside restored DB; pg_dump copies disclosed) | partial (3.3 pg_dump disclosure in uncommitted runbook; SLAs provisional, Q-3); see 12.1 |
| NFR-PRIV-4 | 5 | DB 6.2 (audit principal note); ARCH 14 | 1:R; 2:R; 3:R; 4:R (owner sign-off in DECISIONS.md) | not started |
| NFR-PRIV-5 | 5 | ARCH 9.2 | 1:R | not started |
| NFR-PERF-1 | 1 | ARCH 7.3, 12; DB 10 | 1:P (staging load test, release gate) | BLOCKED-ON-OWNER (B-01/B-02/B-07); local baseline does not meet target; see 12.1 |
| NFR-PERF-2 | 1 | ADR 0008; DB 5.3, 10 | 1:P,I (EXPLAIN every PR; staging load test) | partial (EXPLAIN verified except known strict xfail; p95 NOT RUN; staging BLOCKED B-07); see 12.1 |
| NFR-PERF-3 | 1 | ARCH 4 (frontend), 9.2 | 1:P (Lighthouse CI, lab); 2:P (bundle budget) | BLOCKED-ON-OWNER (D-002/B-10) for 1 Lighthouse; 2 verified (local) 106.24 kB; see 12.1 |
| NFR-PERF-4 | 2 | ARCH 5.7, 8 | 1:I,E (faulty fake provider, timeout and polling) | not started |
| NFR-REL-1 | 6 | ARCH 9 | 1:H (external uptime report) | not started |
| NFR-REL-2 | 5 | ARCH 9.2 | 1:H; 2:H (restore drill); 3:R | not started |
| NFR-REL-3 | 1 | ARCH 8; DB 6.1; API 7 (EP-ADM-08,09); ADR 0005 | 1:I (worker SIGKILL and restart); 2:I,E | implemented, full-suite run pending (3.2 dead-letter view); 3.1 verified (local); see 12.1 |
| NFR-REL-4 | 1 | DB 11; ARCH 9.4 | 1:M (empty, previous release, downgrade, drift, catalog); 2:R | partial (previous-release upgrade NOT RUN, no release exists; 0009 pending); see 12.1 |
| NFR-REL-5 | 1/5 | ARCH 9.4; ADR 0007; API 7 (EP-OPS-02) | 1:H (rollback rehearsal on staging); 2:R | BLOCKED-ON-OWNER (B-01/B-02); no test; see 12.1 |
| NFR-OPS-1 | 1 | ARCH 7.5; API 1.5, 1.9 | 1:I,S | verified (local) 2026-10-14; see 12.1 |
| NFR-OPS-2 | 5 | ARCH 13 (Phase 5) | 1:I,H; 2:H (test alert delivered) | not started |
| NFR-OPS-3 | 1 | DB 5.1, 5.2; API 7 (EP-ADM-01,02) | 1:I,E | implemented, full-suite run pending; see 12.1 |
| NFR-OPS-4 | 2 | DB 7 (ai_calls); API 9 (EP-AI-02) | 1:I | not started |
| NFR-OPS-5 | 5 | ARCH 9.4 | 1:R,H (runbook walk-through) | not started |
| NFR-QA-1 | 1 | ARCH 9.4, 11 | 1:R (CI run evidence); 2:R (branch protection screenshot or API output) | BLOCKED-ON-OWNER (B-02); CI jobs verified locally 2026-10-11; see 12.1 |
| NFR-QA-2 | 1 | ARCH 11 | 1:S (traceability check script); 2:R (coverage thresholds in CI config) | partial (traceability check script not implemented; per-module thresholds not set); see 12.1 |
| NFR-QA-3 | 1 | ARCH 10, 11 | 1:E | BLOCKED-ON-OWNER (D-002); no test exists |
| NFR-QA-4 | 1 | ARCH 10 | 1:E (compose-smoke job on clean checkout) | BLOCKED-ON-OWNER (B-02) for CI run; compose-smoke verified locally 2026-10-11; see 12.1 |
| NFR-QA-5 | 1 | ARCH 4 (frontend) | 1:A (axe on core pages, plus keyboard tests) | BLOCKED-ON-OWNER (D-002); no test exists |
| NFR-QA-6 | all | ARCH 13 | 1:R (phase-exit checklist) | partial (traceability updated 2026-10-14; phase-exit checklist T31/T32 not done) |
| NFR-COST-1 | 1 | ARCH 2, 9.1; ADR 0007 | 1:R,S (CI: no live network, no real keys); 2:R | verified (document review) 2026-10-14; see 12.1 |
| NFR-COST-2 | 5 | DB 7 (ai_calls) | 1:I | not started |

### 12.1 Phase 1 verification (QA, 2026-10-14)

ROADMAP Phase 1 exit criterion 13. Keyed by requirement ID; the table above keeps its columns and only its Status cell changed. Requirement text and ACs are unchanged.

**Evidence baseline.** "verified (local)" means the cited tests exist and the latest recorded full run passed them. That run is PROGRESS "Latest verification" (2026-10-14, HEAD 17debba tree): backend full DB suite 1721 passed, 2 skipped (previous-release migration NOT RUN, no release exists; perf timing NOT RUN without `RUN_PERF=1`), 1 strict xfail (`integration/perf/test_query_plans.py::test_unfiltered_count_avoids_seq_scan_on_jobs`); frontend `node:test` 185/185; `npm run test:headers` 5/5; `npm run size` 106.24 kB. Runs dated 2026-10-11 (PROGRESS T04 evidence: actionlint, gitleaks, pip-audit, npm audit, compose-smoke) are cited with that date. Nothing was run for this update.

**Pending tests.** These are in uncommitted or modified files and were not part of that run. They are marked `(pending)` below. A row that depends only on them for some AC is `implemented, full-suite run pending`. Untracked files: `integration/cli_admin/test_cli_admin_rg5.py`, `integration/identity/test_identity_rg5.py`, `integration/jobs/test_jobs_freshness_rg5.py`, `integration/privacy/test_privacy_rg5.py`, `security/test_identity_gaps.py`, `security/test_log_scrub.py`, `security/test_route_policy_golden.py`, `unit/identity/test_smtp_implicit_tls.py`, `scripts/staging-preflight.test.mjs` (run by `npm run test:staging`, not by `npm test`), and migration `0009_rg5_fixes.py`. Phase 1 verification gap closures (QA, 2026-10-14, untracked; each run on its own scratch DB, not in a full-suite run): `integration/identity/test_password_at_rest.py`, `integration/identity/test_session_timeouts.py`, `integration/ingest/test_status_sync_unseen_8_days.py`, `integration/jobs/test_jobs_filters_visibility.py`, `security/test_cors.py`, `unit/platform/test_env_example.py`, `test_traceability_census.py`; `backend/pyproject.toml` registers the `req` marker. Modified files: `integration/privacy/test_privacy_api.py` (e-mail-hit scan added to the full-deletion test), `unit/test_cli_admin_units.py` (2 new tests), `migrations/privilege_matrix.py`, `integration/identity/conftest.py`.

**Status legend.** `verified (local)`: every Phase 1 AC has a passing test, or a document review for R-type ACs. A planned Playwright (E) duplicate of an AC that is already proven at U/I is listed as BLOCKED but does not downgrade the row. `partial`: at least one Phase 1 AC lacks a test that the agent could write. `BLOCKED-ON-OWNER (<id>)`: the missing evidence needs an owner decision, such as D-002 (Vitest/Playwright/axe/Lighthouse), D-001/B-03 (live Jobicy) or B-01/B-02/B-07 (staging, push/CI, staging load test). `not started`: Phase 2+ rows; their planned tests are written in their phase.

**Notation.** Backend paths are relative to `backend/tests/`; frontend paths start with `src/` or `scripts/`. Frontend titles are quoted, abbreviated. Test IDs: TEST_STRATEGY section 3 plans `@pytest.mark.req("<AC key>")` markers and `test_FR_..._n__behavior` names. The `req` marker is registered in `backend/pyproject.toml` (2026-10-14) and is used only by the gap-closure tests listed under Pending tests; ruff N802 forbids upper-case function names, so those use the lower-case form `test_fr_auth_1_3__<behavior>`. Existing tests were not retrofitted: besides those, only `sec(...)` markers exist (SEC-*/APR-T-* IDs, 97 uses). So the mapping below is mostly by test content, and the planned layer IDs (e.g. `FR-AUTH-1.3/I`) have no literal implementation.

#### Authentication (FR-AUTH)
- **FR-AUTH-1** implemented, full-suite run pending. 1.0: `integration/identity/test_identity_flow.py::test_registration_responses_are_identical_and_only_a_valid_invite_creates`, `::test_closed_mode_creates_nothing`, `::test_uninvited_request_for_an_existing_email_sends_no_notice`. 1.1: same, plus `::test_every_registration_branch_hashes_once` [SEC-AUTH-10]. 1.2: `unit/identity/test_identity_units.py::test_password_rules` (length + local common list), `test_identity_flow.py::test_password_policy_and_policy_versions`, `src/features/auth/validation.test.ts` "password rules". 1.3: `unit/identity/test_identity_units.py::test_argon2_parameters_meet_the_owasp_floor` (Argon2id) and `integration/identity/test_identity_definers.py::test_raw_app_roles_cannot_touch_identity_secrets`. DB-dump scan (pending): `integration/identity/test_password_at_rest.py::test_fr_auth_1_3__no_plaintext_or_reversible_password_anywhere_in_the_database` (after register, change and reset, the superuser scans every column of every table for each password as raw, hex and base64 text and as bytes, with a canary-table negative control; the hash is Argon2id, verifies only the current password, and is salted per user). 1.4: `test_identity_flow.py::test_password_policy_and_policy_versions`, `::test_policy_acceptance_endpoints`.
- **FR-AUTH-2** implemented, full-suite run pending. 2.1: `integration/profile/test_profile_api.py::test_unverified_user_gets_403`, `integration/jobs/test_jobs_api.py::test_anonymous_and_unverified_are_refused` (AI endpoints are Phase 2). 2.2: `test_identity_flow.py::test_verification_token_single_use_and_generic_400`, `::test_expired_verification_token_is_rejected`, `::test_no_raw_token_or_link_readable_before_or_after_delivery`. 2.3: `test_identity_flow.py::test_global_auth_ceiling_counts_when_ip_limits_are_off` (resend route in the parametrized limit test). 2.4: only `integration/identity/test_identity_rg5.py::test_email_verification_revokes_every_existing_session` (pending). 1:E BLOCKED (D-002).
- **FR-AUTH-3** implemented, full-suite run pending. 3.1: `test_identity_flow.py::test_register_verify_login_session_logout_and_replay` (HttpOnly, Secure, SameSite=lax), `src/sourceGuards.test.ts` "no web storage or document.cookie access". 3.2: same flow test (replayed cookie gives 401). 3.3 (pending): `integration/identity/test_session_timeouts.py::test_fr_auth_3_3__configured_lifetimes_and_sliding_idle_window`, `::test_fr_auth_3_3__idle_timeout_30_minutes`, `::test_fr_auth_3_3__absolute_timeout_8_hours` (timestamps moved by the superuser; 29 min idle and 7 h 59 min age still work; 31 min idle and 8 h 1 min age give 401 SESSION_EXPIRED). 3.4: `::test_login_failures_are_uniform`, `::test_login_rate_limit_keyed_on_submitted_email`, `security/test_identity_gaps.py::test_login_over_the_limit_does_no_argon2_work` (pending). 3.5 is Phase 5. 3.6: `integration/cli_admin/test_cli_admin.py::test_suspend_revokes_sessions_and_unsuspend_restores`. E tests BLOCKED (D-002).
- **FR-AUTH-4** implemented, full-suite run pending. 4.1 and 4.2 (single use, sessions revoked): `test_identity_flow.py::test_password_reset_revokes_sessions_and_is_single_use`; token hashed: `::test_no_raw_token_or_link_readable_before_or_after_delivery`. 4.2 expiry: only `security/test_identity_gaps.py::test_invalid_reset_tokens_do_no_argon2_work` (pending). The 1 h TTL value is not asserted. 4.3: `::test_global_auth_ceiling_counts_when_ip_limits_are_off` (forgot route).
- **FR-AUTH-5** verified (local). 5.1: `test_identity_flow.py::test_csrf_rejections_on_unauthenticated_unsafe_routes`, `::test_csrf_rejections_on_authenticated_routes`; `src/api/client.test.ts` "CSRF header (API_SPEC 1.3)". 5.2: `::test_cross_origin_request_never_reaches_the_session_lookup`. The browser-level 2:E test is BLOCKED (D-002).
- **FR-AUTH-7** partial. 7.1/7.3: `test_identity_definers.py::test_users_guard_refuses_self_promotion_even_for_identity_paths`. CLI allowlist: `security/test_identity_gaps.py::test_create_admin_refuses_emails_outside_the_allowlist`, `::test_create_admin_sets_role_verification_and_one_audit_row` (pending). 7.4: `unit/platform/test_settings.py::test_deployed_admin_api_without_totp_refused`, `security/test_route_policies.py::test_admin_routes_are_not_found_when_admin_api_is_off`. **Gap:** 7.2 (per-endpoint 403 for non-admins) and the `admin_reauth` level have no test because no HTTP admin routes are built (T22 not built; CLI-only per D-012/D-017). They become testable when the routes exist.

#### Profile (FR-PROF)
- **FR-PROF-1** BLOCKED-ON-OWNER (D-002) for the UI half of 1.2. 1.1: `unit/profile/test_profile_rules.py::test_required_fields_and_lengths`, `::test_url_fields_accept_http_and_https_only`, `src/features/profile/profileForms.test.ts` "fact body". 1.2 (API): `integration/profile/test_profile_api.py::test_fact_crud_round_trip_and_revision`, `::test_every_collection_creates_and_lists`. 1.3: `::test_other_users_fact_ids_are_404_identical_to_unknown_ids`, `security/test_cross_user_matrix.py::test_registered_resources_hide_user_a_rows_from_user_b`, `security/profile/test_profile_catalog.py::test_app_api_cannot_write_another_users_profile_row`.
- **FR-PROF-2** verified (local). 2.1: `test_profile_api.py::test_patch_preferences_partial_update_null_clears_and_bumps_revision`, `unit/profile/test_profile_rules.py::test_null_clears_and_absent_keeps`. 2.2: `::test_salary_requires_currency_and_period_together`, `profileForms.test.ts` "preferences: salary needs currency and period". 2.3: `integration/jobs/test_jobs_api.py::test_match_endpoint_cache_and_profile_revision`, `unit/matching/test_fit.py::test_role_preference`, `::test_arrangement_preference`, `::test_salary_rules`.
- **FR-PROF-3** verified (local). 3.1: `unit/profile/test_profile_rules.py::test_client_cannot_send_source_or_unknown_fields`, `test_profile_api.py::test_source_cannot_be_set_and_urls_must_be_http`, `security/profile/test_profile_catalog.py::test_database_checks_reject_invalid_rows_as_app_api`. 3.2: `test_profile_api.py::test_confirmed_facts_excludes_unconfirmed_extracted_facts`, `test_jobs_api.py::test_only_confirmed_facts_feed_matching`, `unit/matching/test_fit.py::test_unconfirmed_resume_facts_never_feed_matching`. The draft half is Phase 3.
- **FR-PROF-4** verified (local). 4.1: `unit/profile/test_profile_rules.py::test_completeness_lists_missing_match_inputs_with_impact`, `::test_complete_profile_has_nothing_missing`, `test_profile_api.py::test_get_profile_for_a_new_user_returns_defaults_counts_and_missing`. 4.2: jobs integration tests run with empty-profile users. The 2:E test is BLOCKED (D-002).

#### Sources and ingestion (FR-SRC)
- **FR-SRC-1** BLOCKED-ON-OWNER (D-001/B-03) for 2a. 1: `docs/sources/jobicy.md` and `unit/sources/jobicy/test_fetch.py::test_constants_follow_the_register`. 2: `integration/ingest/test_ingest.py::test_jobicy_is_seeded_disabled_and_cannot_be_enabled_incomplete`, `integration/cli_admin/test_cli_admin.py::test_enabling_the_pending_jobicy_entry_fails_on_the_db_check`, `::test_enable_complete_entry_and_unknown_source`. 3: register review (R).
- **FR-SRC-2** verified (local). 1: `unit/sources/test_import_contracts.py` (3 tests), `unit/sources/jobicy/test_fetch.py`, `test_normalize.py`, `test_status.py`. 2: `integration/ingest/test_ingest.py` on synthetic fixtures, `unit/sources/jobicy/test_fixtures_provenance.py::test_all_fixtures_are_labelled_synthetic`. 3 is Phase 2.
- **FR-SRC-3** verified (local). 1: `integration/worker/test_worker_db.py::test_worker_refuses_a_role_other_than_app_worker`, `::test_once_drains_and_exits_zero`, `unit/worker/test_import_boundary.py`. 2 (fake clock): `unit/sources/jobicy/test_fetch.py::test_min_pass_interval_blocks_early_pass_without_any_request`, `::test_pass_allowed_exactly_after_min_interval`, `test_ingest.py::test_min_interval_is_honoured_without_any_request`, `test_status.py::test_status_check_within_an_hour_is_rate_limited_without_a_request`. 3: `unit/queue/test_backoff.py::test_exponential_full_jitter_ceiling_and_cap`, `test_fetch.py::test_backoff_grows_is_capped_and_never_storms`, `test_ingest.py::test_invalid_items_are_quarantined_with_reason_and_not_retried`.
- **FR-SRC-4** implemented, full-suite run pending. 4.1: `test_ingest.py::test_outage_keeps_existing_jobs_and_records_a_failed_run`, `src/lib/viewState.test.ts` "stale keeps the data". The API stale indicator is asserted only in `integration/jobs/test_jobs_freshness_rg5.py::test_source_outage_marks_jobs_stale_and_recovery_clears_it` (pending). 4.2: `integration/ingest/test_ingest_hardening.py::test_db_rejection_quarantines_one_item_and_keeps_the_rest`, `::test_mass_quarantine_is_partial_degraded_and_never_marks_jobs_missed`. 4.3: only `integration/cli_admin/test_cli_admin_rg5.py::test_source_status_shows_health_and_the_last_run_after_an_outage` (pending).
- **FR-SRC-5** verified (local). 5.1: `test_cli_admin.py::test_disable_is_the_kill_switch_and_is_audited`, `test_ingest.py::test_kill_switch_stops_fetching`, `test_ingest_hardening.py::test_kill_switch_flipped_mid_pass_stores_nothing`, `test_jobs_api.py::test_detail_contract_and_disabled_source_is_404`. 5.2: `test_cli_admin.py::test_takedown_deletes_an_unreferenced_job_and_tombstones_it`, `::test_reingest_does_not_resurrect_a_taken_down_job`, `test_ingest.py::test_tombstoned_posting_is_not_reingested`, `integration/cli_admin/test_cli_admin_review.py::test_takedown_racing_an_ingestion_insert_is_not_resurrected`. The 1:E test is BLOCKED (D-002).
- **FR-SRC-6** BLOCKED-ON-OWNER (D-002) because the render-level ACs need Playwright or Vitest. Verified (local): `test_ingest.py::test_pass_stores_valid_items_with_trusted_input_rules`, `test_jobs_api.py::test_list_contract_pagination_and_cursor_tampering`, `src/api/jobs.test.ts` "an item without attribution or canonical URL is rejected and counted, not shown", `src/sourceGuards.test.ts` "every data view goes through <DataView>".
- **FR-SRC-7** BLOCKED-ON-OWNER (D-002) for 7.2 (Playwright XSS). 7.1: `unit/sources/test_sanitize.py::test_xss_corpus_yields_no_active_content`, `src/lib/safeContent.test.ts`, `src/sourceGuards.test.ts` "no raw HTML sinks anywhere in src" [SEC-XSS-06]. 7.3: `test_sanitize.py::test_contacts_are_stripped`, `::test_raw_html_is_kept_only_as_sha256`, `unit/sources/jobicy/test_normalize.py::test_no_logo_and_no_raw_html_anywhere_on_the_job`. 7.4: `test_sanitize.py::test_rel_matches_frontend_constant`.

#### Discovery (FR-DISC)
- **FR-DISC-1** verified (local). 1: `unit/sources/jobicy/test_normalize.py::test_full_field_mapping`, `::test_model_refuses_a_logo_field`, `::test_sponsorship_is_always_unstated_without_evidence`, `src/sourceGuards.test.ts` "no <img> elements", `src/api/jobs.test.ts` "detail decoder: ... apply_url null". 2: `test_normalize.py::test_missing_optional_fields_stay_null`, `::test_unusable_salary_is_dropped_not_guessed`.
- **FR-DISC-2** verified (local) for the Phase 1 ACs. 1: `test_ingest.py::test_reingesting_the_same_fixtures_creates_no_duplicates_or_changes`, `integration/ingest/test_kill_restart.py::test_sigkill_mid_pass_then_restart_leaves_no_duplicates_and_no_lost_state`. 3: `test_normalize.py::test_dedup_key_matches_same_job_under_another_id` (positive and negative asserts). 2 (cross-source) is Phase 2.
- **FR-DISC-3** implemented, full-suite run pending. 3.1: `test_jobs_api.py::test_list_contract_pagination_and_cursor_tampering` (freshness field), `src/features/jobs/matchDisplay.test.ts` "freshness"; the UI part is BLOCKED (D-002). 3.2: `test_ingest.py::test_missed_full_passes_trigger_status_check_and_only_closed_closes`, `test_fetch.py::test_page_cap_ends_pass_as_partial`. 8-day branch (pending): `integration/ingest/test_status_sync_unseen_8_days.py::test_fr_disc_3_2__unseen_for_8_days_triggers_the_status_check`, `::test_fr_disc_3_2__unseen_just_under_8_days_is_not_checked`, `::test_fr_disc_3_2__status_candidates_8_day_boundary`, and API visibility `integration/jobs/test_jobs_filters_visibility.py::test_fr_disc_3_2__unseen_for_8_days_is_may_be_closed_not_deleted`. 3.3 (pending): `test_jobs_filters_visibility.py::test_fr_disc_3_3__jobs_past_expires_at_are_excluded`.
- **FR-DISC-4** BLOCKED-ON-OWNER (B-02/B-07) for the 4.3 staging latency only. 4.1: `test_jobs_api.py::test_search_filters_and_injection_strings` (keyword, country, arrangement, source), `::test_state_save_dismiss_restore_and_errors` (state), `src/features/jobs/filters.test.ts`. Company, seniority, salary presence and posted-within exact result sets (pending): `integration/jobs/test_jobs_filters_visibility.py::test_fr_disc_4_1__company_seniority_salary_and_posted_within_filters`. 4.2: `::test_list_contract_pagination_and_cursor_tampering`, `integration/jobs/test_jobs_hardening.py::test_cursor_is_bound_to_the_caller`. 4.3: `integration/perf/test_query_plans.py` (local EXPLAIN on 10k synthetic jobs); `test_latency_baseline.py` NOT RUN in the full suite; staging BLOCKED (B-02/B-07). 4.4: `::test_search_filters_and_injection_strings`.
- **FR-DISC-5** verified (local). 1: `test_jobs_api.py::test_dismissal_is_per_user`, `security/test_cross_user_matrix.py::test_registered_resources_hide_user_a_rows_from_user_b`. 2: `::test_state_save_dismiss_restore_and_errors`. 3: `::test_report_once_then_409_and_reason_allowlist`, `test_jobs_hardening.py::test_daily_report_cap`, `test_cli_admin.py::test_report_list_has_no_reporter_identity_and_resolve_is_audited`. E tests BLOCKED (D-002).
- **FR-DISC-6** BLOCKED-ON-OWNER: D-002 for 1, 2 and 4 (Playwright over >= 50 rendered jobs, DOM href scan, `window.open` flags), and B-02/D-001 for 3 (live staging link check). Unit and integration support (verified, local): `src/features/jobs/matchDisplay.test.ts` "external links are https only; apply destination is stated", `src/lib/safeContent.test.ts` "safeHref allows only absolute http(s) URLs", `test_normalize.py::test_hostile_or_odd_canonical_urls_are_quarantined`. No test covers 6.4 (`noopener,noreferrer` on the employer-page open).

#### Matching (FR-MATCH)
- **FR-MATCH-1** verified (local). 1: `unit/matching/test_fit.py::test_algo_version_and_weights_documented`, `::test_hand_computed_full_score`. 2: `unit/matching/test_golden.py::test_golden_vector`, `::test_repeat_100_times_byte_identical`, `::test_fresh_process_with_different_hash_seed`. 3: `test_fit.py::test_algo_version_and_weights_documented`, `test_jobs_api.py::test_match_endpoint_cache_and_profile_revision`. 4: `test_fit.py::test_output_is_labelled_fit_and_never_a_probability`, `src/sourceGuards.test.ts` "the hiring-probability phrase appears exactly once", `matchDisplay.test.ts` "the disclaimer ... denies being a probability". The 4:E test is BLOCKED (D-002).
- **FR-MATCH-2** verified (local). 1: `test_fit.py::test_hand_computed_full_score`, `src/api/jobs.test.ts` "match decoder". 2: `test_fit.py::test_missing_profile_data_is_not_scored_and_excluded`, `::test_nothing_scored_gives_no_score`, `matchDisplay.test.ts` "missing fit data". The 2:E test is BLOCKED (D-002).
- **FR-MATCH-3** BLOCKED-ON-OWNER (D-002) for 3.1, which requires a Playwright fixture plus a copy scan. Support (verified, local): `unit/matching/test_eligibility.py::test_high_fit_ineligible_is_flagged_and_eligibility_always_beside_fit`, `test_jobs_api.py::test_fit_desc_sort_note_and_order`, `matchDisplay.test.ts` "high fit with ineligible or unknown eligibility warns". 3.2: `test_eligibility.py::test_sponsorship_not_applicable_when_no_sponsorship_needed`, `::test_overall_rules`. 3.3: `unit/matching/test_properties.py::test_missing_required_facts_are_never_eligible`, `::test_removing_information_never_moves_a_status_to_eligible`. The full rules are Phase 2.
- **FR-MATCH-4** verified (local). 1: `unit/sources/jobicy/test_normalize.py::test_geo_classification`, `unit/matching/test_taxonomy.py::test_geo_variants`. 2: `test_taxonomy.py::test_classification_cites_a_span_that_exists`, `test_normalize.py::test_geo_on_normalized_job_records_evidence_and_locations`. 3: `test_normalize.py::test_bare_remote_is_never_worldwide`, `test_taxonomy.py::test_unparseable_is_never_worldwide`, `matchDisplay.test.ts` "bare remote is never worldwide".

#### Privacy, UX and admin (FR-PRIV, FR-UX, FR-ADM)
- **FR-PRIV-1** verified (local). 1: `integration/privacy/test_privacy_api.py::test_export_requires_reauth_and_same_origin_then_returns_the_users_data` (also asserts the `privacy.export` audit row), `::test_export_is_rate_limited_per_user_per_day`, `security/test_security_headers.py::test_streaming_export_response_carries_the_headers`. 2: `::test_export_contains_only_the_callers_rows`, `unit/privacy/test_privacy_units.py::test_every_user_owned_table_has_an_export_decision` (applications and drafts are Phase 3). 3: export is synchronous. E tests BLOCKED (D-002).
- **FR-PRIV-2** verified (local). 1: `test_privacy_api.py::test_deletion_request_needs_reauth_and_exact_confirmation`. 2: `integration/privacy/test_deletion_db.py::test_delete_order_covers_every_user_owned_table`, `::test_no_text_or_json_column_keeps_the_user_id_or_principal_after_the_purge`, `test_privacy_api.py::test_full_deletion_mail_first_then_purge_ledger_and_completed_status`. 3: `test_deletion_db.py::test_delete_user_is_single_use_and_removes_every_user_row`. RG5 additions (pending): the e-mail-hit scan in the full-deletion test, `test_cli_admin_rg5.py::test_delete_user_removes_the_users_invites_only`, and `test_privacy_rg5.py::test_user_chain_verifies_after_the_user_is_deleted`. Object storage and search indexes do not exist in Phase 1. Backup ageing is document-only (BACKUP NOTE, uncommitted `docs/runbooks/`).
- **FR-PRIV-3** implemented, full-suite run pending. 3.1: `test_identity_flow.py::test_policy_acceptance_endpoints`, `test_privacy_api.py::test_policy_acceptance_history_is_own_only`, `integration/identity/test_policy_documents.py::test_current_policies_carry_hash_and_spa_url`. 3.2: only `integration/identity/test_identity_rg5.py::test_new_policy_version_requires_acceptance_then_clears` (pending). `src/features/auth/policies.test.ts` covers the gate URLs, not the re-prompt.
- **FR-UX-1** BLOCKED-ON-OWNER (D-002). No test exists: there are no 360 px viewport, axe or keyboard tests.
- **FR-UX-2** BLOCKED-ON-OWNER (D-002) for 2.1, which requires Playwright per view. Support (verified, local): `src/lib/viewState.test.ts` (loading, error, empty, stale, partial), `src/sourceGuards.test.ts` "every data view goes through <DataView>" and "DataView wires all five shared state components". 2.2 is review only.
- **FR-ADM-1** implemented, full-suite run pending. 1.1: enable/disable verified (`test_cli_admin.py::test_disable_is_the_kill_switch_and_is_audited`); the health listing is only `test_cli_admin_rg5.py::test_source_status_shows_health_and_the_last_run_after_an_outage`, `::test_main_source_status_and_queue_list` (pending). 1.2: `test_cli_admin.py::test_report_list_has_no_reporter_identity_and_resolve_is_audited`, `integration/cli_admin/test_cli_admin_security.py::test_admin_reports_view_is_invoker_and_unreadable_by_app_roles`. 1.3: same plus `test_cli_admin_security.py::test_main_runs_a_command_prints_the_audit_id_and_no_url`. 1.4: `security/test_route_policies.py::test_admin_routes_are_not_found_when_admin_api_is_off`, `unit/platform/test_settings.py::test_deployed_admin_api_without_totp_refused`, `unit/test_cli_admin_units.py::test_admin_commands_refuse_runtime_env`. 1.5: `test_cli_admin.py::test_host_change_is_two_step_and_resets_the_decision`, `::test_host_change_token_is_bound_to_the_current_state`. The CLI/HTTP audit-parity test is deferred (D-017).

#### Security (NFR-SEC)
- **NFR-SEC-1** verified (local). 1: `security/test_route_policies.py::test_every_route_declares_a_policy`, `::test_enumeration_fails_on_a_deliberately_unprotected_route`; golden table `security/test_route_policy_golden.py` (pending). 2: `security/test_cross_user_matrix.py`, `test_profile_api.py::test_other_users_fact_ids_are_404_identical_to_unknown_ids`.
- **NFR-SEC-2** verified (local). 1: `security/test_rls_registry.py` (8 tests), `security/test_repo_scope_lint.py` (4), `unit/platform/test_tenancy.py` (6). 2: `security/test_cross_user_matrix.py` (6, with negative controls). It is wired into `ci.yml`, but no GitHub-hosted run exists (B-02).
- **NFR-SEC-3** BLOCKED-ON-OWNER (D-002) for 3.2 (Playwright XSS corpus). 3.1: `unit/platform/test_errors.py::test_validation_error_does_not_echo_input`, `test_jobs_hardening.py::test_jobs_text_inputs_reject_controls_with_422`, `::test_profile_free_text_rejects_controls_with_422`, `unit/profile/test_profile_rules.py::test_required_fields_and_lengths`. Unit XSS support: `unit/sources/test_sanitize.py::test_xss_corpus_yields_no_active_content`, `src/lib/safeContent.test.ts`.
- **NFR-SEC-4** BLOCKED-ON-OWNER (B-02/B-08) for the staging header test only. 4.1: `security/test_security_headers.py` (11), `src/security/csp.test.ts`, and `scripts/preview-headers.test.mjs` against the local production preview (5/5). The staging header test is BLOCKED (B-02/B-08). 4.2 (pending): `security/test_cors.py::test_nfr_sec_4_2__no_cors_grant_on_simple_or_preflight_requests`, `::test_nfr_sec_4_2__credentialed_request_from_a_foreign_origin_gets_no_grant` (no `Access-Control-*`, no `Vary: Origin`, no reflected Origin, preflight included), with `::test_negative_control_the_checker_detects_a_permissive_cors_app`.
- **NFR-SEC-5** verified (local) for the Phase 1 adapter part. 1: `unit/sources/test_safe_http.py::test_non_global_addresses_are_refused`, `::test_more_non_global_ipv6_ranges_are_refused`, `::test_proxy_environment_variables_are_ignored`, `::test_url_is_refused_before_any_request`. 2: `::test_dns_rebinding_second_hop_resolving_private_is_refused`, `::test_redirect_targets_are_rechecked`. The Phase 4 part is not started.
- **NFR-SEC-6** verified (local). 1: auth via `test_identity_flow.py::test_login_rate_limit_keyed_on_submitted_email` and `::test_global_auth_ceiling_counts_when_ip_limits_are_off`; search and writes via `test_jobs_hardening.py::test_write_and_search_limits_answer_429`; export via `test_privacy_api.py::test_export_is_rate_limited_per_user_per_day`. AI and upload limits are Phase 2. 2: `integration/jobs/test_read_limit.py::test_read_limit_answers_429_with_retry_after_per_user`. 3: `unit/identity/test_identity_units.py::test_forwarded_ip_trusted_only_with_the_edge_secret`, `::test_spoofed_forwarded_prefix_is_ignored`. 4: `::test_ipv6_aggregates_to_slash_64`, `::test_limiter_keys_are_peppered_hmacs`, `test_identity_flow.py::test_reauth_counts_failures_only`.
- **NFR-SEC-7** BLOCKED-ON-OWNER (B-01/B-02) for 7.3 only. 1: gitleaks full-history scan (`.github/workflows/security.yml`) was run locally on 2026-10-11 with "no leaks found" plus a negative control. The log side is covered under NFR-PRIV-2. 7.2 (pending): `unit/platform/test_env_example.py::test_nfr_sec_7_2__every_setting_is_in_env_example`, `::test_nfr_sec_7_2__exclusions_are_current_and_justified`, `::test_negative_control_a_missing_name_is_reported`. `scripts/staging-preflight.test.mjs` checks the staging env template (pending, `npm run test:staging`). 7.3: BLOCKED (B-01/B-02). 7.4: `unit/platform/test_settings.py::test_deployed_with_migrator_credential_in_runtime_env_refused`, `::test_migrator_url_in_runtime_env_refused_in_local_envs_too`, `::test_settings_model_has_no_migrator_field`.
- **NFR-SEC-8** verified (local, 2026-10-11 run). 1: `uv lock --check`, `uv sync --frozen`, `npm ci` (lockfiles). 2: pip-audit "No known vulnerabilities found" and `npm audit --audit-level=high` with 0 vulnerabilities (PROGRESS T04 evidence). These were not re-run on 2026-10-14, and the GitHub CI run is BLOCKED (B-02).
- **NFR-SEC-11** BLOCKED-ON-OWNER (D-002) for the XSS E tests only. The Phase 1 categories have tests: auth, authz/cross-user, CSRF and SSRF are cited above, and 97 `sec(...)` markers exist. XSS has only unit and source-guard tests (E BLOCKED, D-002). Uploads, prompt injection and approval replay are Phase 2/3. Census (pending): `test_traceability_census.py::test_nfr_qa_2_1__every_test_cited_in_prd_12_1_exists`, `::test_nfr_qa_2_1__req_markers_name_existing_acceptance_criteria`, `::test_negative_control_bad_citations_and_keys_are_reported`.

#### Privacy NFRs (NFR-PRIV)
- **NFR-PRIV-1** verified (local). 1: `docs/DATA_INVENTORY.md`. 2: `test_data_inventory.py::test_every_model_table_has_an_inventory_row`, `::test_the_check_fails_for_an_unlisted_table`.
- **NFR-PRIV-2** verified (local). `unit/platform/test_logging.py::test_pii_markers_as_extra_fields_are_dropped_not_scrubbed`, `::test_request_with_pii_in_headers_query_and_body_never_reaches_logs`, `::test_free_text_message_and_args_never_emitted`. The route-wide marker test `security/test_log_scrub.py::test_no_marker_reaches_any_log_across_every_route` is pending.
- **NFR-PRIV-3** partial. 1 (provisional SLAs): `test_deletion_db.py::test_sla_monitor_counts_and_worker_warns`; D-009 records the defaults and Q-3 is open. 2: `integration/identity/test_policy_documents.py::test_policy_document_text_matches_hash_and_is_labelled_draft`. 3: `unit/privacy/test_privacy_units.py::test_ledger_fsyncs_the_file_and_the_new_parent_directory`, `unit/identity/test_identity_units.py::test_worker_requires_an_absolute_deletion_ledger_path`, `test_cli_admin.py::test_replay_redeletes_restored_users_and_is_idempotent`. **Gap:** the `pg_dump` copy disclosure (R) exists only in the uncommitted `docs/runbooks/`.

#### Performance, reliability and operations (NFR-PERF, NFR-REL, NFR-OPS)
- **NFR-PERF-1** BLOCKED-ON-OWNER (B-01/B-02/B-07) for the staging load test. The local opt-in baseline (`integration/perf/test_latency_baseline.py::test_local_latency_baseline`, `docs/perf/phase1-local-baseline.md`) is NOT RUN in the full suite. Its recorded result (single-process p95 526 ms at 10 clients) **does not meet** the 300 ms target. Locust is NOT RUN (D-002/B-10).
- **NFR-PERF-2** partial. EXPLAIN checks: `integration/perf/test_query_plans.py` (9 pass), plus 1 strict xfail (`::test_unfiltered_count_avoids_seq_scan_on_jobs`, a known unfiltered-count seq scan). The p95 search latency is not measured in the full suite. Staging is BLOCKED (B-07).
- **NFR-PERF-3** BLOCKED-ON-OWNER (D-002/B-10) for 1 (Lighthouse CI, NOT RUN). 2 is verified (local): `npm run size` (`scripts/check-bundle-size.mjs`) gives 106.24 kB of the 200 kB budget.
- **NFR-REL-3** implemented, full-suite run pending. 1: `integration/ingest/test_kill_restart.py::test_sigkill_mid_pass_then_restart_leaves_no_duplicates_and_no_lost_state`, `integration/worker/test_worker_db.py::test_concurrent_workers_run_each_job_exactly_once`. 2: dead-job requeue is verified (`test_cli_admin.py::test_queue_retry_requeues_a_dead_job_and_the_worker_guard_still_holds`), but the dead-letter list itself is only `test_cli_admin_rg5.py::test_queue_list_shows_dead_jobs_without_payload_or_secret` (pending).
- **NFR-REL-4** partial. 1: `migrations/test_migrations.py::test_upgrade_from_empty_to_head`, `::test_downgrade_rehearsal_and_reupgrade_restore_identical_catalog`, `migrations/test_migration_freeze.py`. `::test_previous_release_upgrade` is NOT RUN (skipped: no release tag exists), and the uncommitted migration 0009 has not been through a full run. 2: `migrations/test_migration_lint.py::test_annotation_with_plan_allows_and_without_plan_does_not`.
- **NFR-REL-5** BLOCKED-ON-OWNER (B-01/B-02). No test exists. Staging rollback has not been rehearsed (`deploy-staging.yml.disabled` and `infra/staging/` are uncommitted).
- **NFR-OPS-1** verified (local). `unit/platform/test_request_id.py` (6 tests, including `::test_error_body_carries_same_request_id`), `unit/platform/test_logging.py::test_allowed_fields_are_exactly_the_documented_set`.
- **NFR-OPS-3** implemented, full-suite run pending. The only test is `test_cli_admin_rg5.py::test_source_status_shows_health_and_the_last_run_after_an_outage`, `::test_source_status_of_a_never_run_source_has_no_last_run` (pending).

#### Quality and cost (NFR-QA, NFR-COST)
- **NFR-QA-1** BLOCKED-ON-OWNER (B-02). `ci.yml` and `security.yml` jobs were run locally on 2026-10-11 (PROGRESS T04 evidence). No GitHub-hosted run and no branch protection exist.
- **NFR-QA-2** partial. 2.1 (pending, partial): `test_traceability_census.py` fails when this section cites a backend test that does not exist or a `req` marker names an AC that does not exist. **Gap 2.1:** TEST_STRATEGY 3 checks (a) and (c), an M-requirement AC with no test ID and a Test-column layer with no test, are not implemented, because existing tests carry no `req` markers. 2.2: `--cov-fail-under=80` is set globally in `ci.yml`; per-module thresholds (100% branch on auth paths) are not configured. The last recorded coverage is 98.45% (2026-10-11, 454 tests).
- **NFR-QA-3** BLOCKED-ON-OWNER (D-002). `npm run test:e2e` is a NOT RUN placeholder.
- **NFR-QA-4** BLOCKED-ON-OWNER (B-02) for the CI run. compose-smoke passed locally in a fresh clone on 2026-10-11.
- **NFR-QA-5** BLOCKED-ON-OWNER (D-002). No axe test exists.
- **NFR-QA-6** partial. This table was updated 2026-10-14; the phase-exit checklist (T31/T32) is not done.
- **NFR-COST-1** verified by document review. `docs/DECISIONS.md` D-003 (budget $0) and D-004 (no authorizations granted). The no-live-network rule is enforced by the fixture-only ingest tests and `unit/sources/test_safe_http.py`.

**Counts (110 rows).** 60 rows are Phase 1 (including 1/2, 1/4, 1/5, 1-5 and all):
- verified (local): 24
- implemented, full-suite run pending: 10
- partial: 6
- BLOCKED-ON-OWNER: 20

The other 50 rows are Phase 2+ and stay not started. FR-MATCH-5 is Phase 2, but its Phase 1 column/API part has tests: `test_normalize.py::test_sponsorship_is_always_unstated_without_evidence`, `unit/matching/test_properties.py::test_unstated_or_unknown_sponsorship_never_eligible`.

## 13. Reused ideas from the legacy plan

- Approval bound to canonical-hash of content, single-use via atomic compare-and-set, expiring (15 min default), invalidated by any edit, revocable, with an outstanding-approvals view, and an audit trail (FR-APR-1 to 8). Legacy treated the gate as client-side UX only; here it is a server-side ledger and a real security boundary.
- Derived statuses (approved, handed_off, applied_confirmed) reachable only through gate functions, never generic edit or import (FR-APP-1).
- Source catalogue discipline: official APIs first, attribution, kill switch per adapter, never scrape disallowed sites, never use ATS POST endpoints (FR-SRC-*). Legacy source verdicts (e.g., Remotive, ReliefWeb, Greenhouse GET) are inputs to the Phase 1 adapter choice, not decisions; terms must be re-read (A-5).
- Untrusted content as labelled data, schema-validated outputs, no side-effect tools, no auto-loaded remote images (FR-AI-*, FR-TECH-6).
- Privacy-aware audit logs storing ids/hashes, not content.
- Dropped from legacy: IndexedDB/plaintext local storage, import/export-as-primary-storage, single-user trust assumptions, 15-minute approval for a manual-only "Submitted" attestation (now covers handoff; the legacy `submitted` status is replaced by `applied_confirmed`, set only by the user).

## 14. Assumptions

- A-1 Initial audience is Kenya-based and international remote-oriented job seekers; beta invitation only (not open registration, enforced by FR-AUTH-1) until NFR-PRIV-4 passes. Unconfirmed by the owner.
- A-2 Email delivery will use a transactional provider with a free or low tier; no card attached without authorization.
- A-3 The Claude API is the only model provider at launch; sending resume and job text to it requires user notice and consent (FR-AI-5).
- A-4 Performance targets are initial guesses based on expected beta scale (hundreds of users, tens of thousands of jobs) and will be revalidated by measurement.
- A-5 Prices, free-tier limits and source terms recorded in legacy docs (dated 2026-10-11 and marked unverified) are not relied on; re-verify at design time.
- A-6 "Worldwide remote" is determined only from explicit source text or fields; otherwise unknown.
- A-7 A single region/time zone default (UTC storage, per-user display) is acceptable.
- A-8 Approval TTL default 15 minutes carried over from the legacy design; configurable.
- A-9 Job description text may be stored for display under the register's storage rule; if a source forbids storing descriptions, the adapter stores only metadata and links (decided per source).
- A-10 English-only UI at launch.

## 15. Open questions (owner only)

- Q-1 Budget: what monthly cap (USD or KES) is authorized for hosting, database, email and Claude API during development and beta? Until answered, no paid resource is created, and AI features run only on the fake provider or a capped test key.
- Q-2 Phase 1 source: Jobicy is selected (ADR 0010). OPEN owner action: read Jobicy's binding Terms (not machine-readable; 403 to agents), run `scripts/verify_jobicy_terms.sh`, and record the outcome in `docs/DECISIONS.md`. Live ingestion and public display stay disabled until then.
- Q-3 Confirm retention/deletion/export SLAs (24 h export, 30 days deletion, 35 days backup expiry) and whether the owner accepts operating as data controller from beta (affects ODPC registration).
- Q-4 Confirm recovery objectives (RPO <= 24 h, RTO <= 4 h) are acceptable for a beta, given cost.
- Q-8 Provisional SLAs (NFR-PRIV-3) stay provisional until U-7 (statutory data-subject-rights deadlines) is resolved from the Act's text. Kenya items U-1 to U-15 (SECURITY.md) remain UNRESOLVED.
- Q-5 Is the owner willing to pay for malware scanning of uploads, or accept strict type/size validation plus sandboxed parsing for beta?
- Q-6 Beta size and access model (invite-only count, target dates) and which success metrics the owner wants as numeric targets.
- Q-7 CLOSED (2026-10-11): the BRIEF stack direction replaces the older "backend undecided" line; CLAUDE.md updated.
