# Architecture: Opportunity OS

Status: draft v0.4 (2026-10-11, planning-gate remediation applied: D2, D5 to D11; second security review applied: H-1, H-2, M-1 to M-13, L-1 to L-7; security re-review applied: N-1 to N-4, L-a to L-c; planning-gate follow-up M-1 to M-4 and lows applied: request-context ordering, recipient lookup and per-template email eligibility, deletion-status email before purge, worker queue guard and retention definer, stale-deletion monitor, residual item (6), DB parameter logging off), for independent review (ROADMAP M0.3). Replaces the single-user local-first architecture (kept at `docs/legacy-local-first/ARCHITECTURE.md`, reference only).
Companions: `docs/DATABASE_SCHEMA.md`, `docs/API_SPEC.md`, ADRs in `docs/decisions/` (0002 to 0010). Requirements: `docs/PRD.md`. Phasing: `docs/ROADMAP.md`.

Section numbers in this file are referenced from the PRD traceability table. Do not renumber without updating it.

## 1. Purpose and scope

Defines the system for the multi-user SaaS target. Phase 1 (secure job-discovery slice) is specified in implementable detail. Phases 2 to 4 are specified to the level needed to avoid rework (module seams, tables, ledger design). Phases 5 to 7 are out of scope except for deployment shape.

Out of scope here: threat model (`docs/SECURITY.md`, separate deliverable), test strategy (`docs/TEST_STRATEGY.md`), source register entries (`docs/sources/`), choice of the Phase 1 source (decided: Jobicy, ADR 0010; enabling live ingestion is conditional, section 14).

## 2. Principles

1. Modular monolith plus a separate worker process. One repo, one deployable image, two entrypoints (ADR 0002).
2. The server is the only trust anchor. The browser, job feeds, news feeds, resumes and model output are untrusted (PRD glossary).
3. The approval gate is a database-enforced security boundary, not UI (ADR 0006). Everything that could create an outbound side effect is reachable only through it.
4. Boring technology, one datastore. PostgreSQL holds relational data, sessions, queue, rate-limit counters, audit chain and full-text search until a measured bottleneck says otherwise (PRD C-2, ROADMAP Phase 7 rule).
5. Tenant isolation enforced by one mechanism plus a backstop (ADR 0004).
6. Fail closed: validation failures, hash mismatches, missing evidence and unknown eligibility never resolve toward "allowed" or "eligible".
7. No paid resource without owner authorization (PRD C-4, NFR-COST-1). Design is provider-neutral where the owner has not chosen.

## 3. System overview

```
                         Internet
                            |
        +-------------------+--------------------+
        |                                        |
   Vercel (static SPA)                    (optional, production)
   React/TS/Vite build                    api.<domain> custom host
        |  /api/* rewrite (staging)               |
        v                                         v
+---------------------------- Backend host (container) -------------------------+
|  API process (FastAPI, uvicorn)         Worker process (same image)            |
|   - HTTP middleware: request id,         - claims jobs from Postgres           |
|     security headers, CORS, CSRF,        - source ingestion (safe fetch)       |
|     rate limit                           - email sending                       |
|   - routers -> services -> repos         - account deletion, rematch           |
|   - holds approval consume function      - NO approval/outbound credentials    |
+----------------+---------------------------------+-----------------------------+
                 |                                 |
                 v                                 v
        Managed PostgreSQL  <----------------  (same DB, separate DB roles)
                 |
   Phase 2+:     +--> private S3-compatible object storage (signed URLs, <= 5 min)
   Phase 2+:     +--> Claude API via provider abstraction (API and worker, no side-effect tools)
   Phase 1:      +--> transactional email provider (worker only)
                 +--> documented job source API (worker only, SSRF-guarded client)
```

Processes
- `web`: static SPA on Vercel. No server-side rendering, no secrets, no direct database access.
- `api`: stateless FastAPI app. All state in Postgres. Horizontally scalable in principle; one instance for beta.
- `worker`: same codebase, different entrypoint (`python -m app.worker`). Runs a polling loop, or `--once` to drain the queue and exit (for hosts that only offer scheduled one-shot runs; useful on free-tier staging).
- `migrate`: one-shot `alembic upgrade head` using the migrator DB role, run before the API and worker start on each deploy.

## 4. Module boundaries (backend)

Layout: `backend/app/<module>/` with `models.py` (SQLAlchemy), `repo.py` (queries), `service.py` (use cases, the module's public interface), `schemas.py` (Pydantic), and `api.py` (router) where applicable. Routers live in the module but are mounted by `app/main.py`.

| Module | Responsibility | Phase | May depend on |
|---|---|---|---|
| `platform` | settings, DB engine/session, request context, structured allow-listed logging, error types, clock, id generation, rate limiter, security middleware, safe HTTP client | 1 | stdlib/3rd party only |
| `audit` | append-only hash-chained audit events (ADR 0006); `record()` is the only writer | 1 | platform |
| `queue` | Postgres job queue: enqueue, claim, complete, retry, dead-letter (ADR 0005) | 1 | platform |
| `identity` | users, credentials, email verification, sessions, password reset, roles, policy acceptance, re-auth | 1 | platform, audit, queue (to send email) |
| `profile` | preferences and profile fact entities with provenance and confirmation state | 1 | platform, identity (user context only) |
| `sources` | source register, adapter interface, adapter implementations, ingestion pipeline, source health, kill switch | 1 | platform, queue, audit, `jobs` (write via `jobs.service.upsert_normalized`) |
| `jobs` | normalized job model, dedup, search/filter, user job state, reports, tombstones | 1 | platform, audit |
| `matching` | pure functions: fit score, work-arrangement taxonomy classification, eligibility rules. No DB, no network, no clock | 1 | none (pure; inputs are plain dataclasses) |
| `privacy` | export, deletion orchestration, data inventory hooks | 1 | every module's `service.export_user_data / delete_user_data` hook |
| `admin` | admin-only routers composing other services; every action audited | 1 | identity, sources, jobs, queue, audit |
| `storage` | object storage port and signed URLs | 2 | platform |
| `ai` | provider abstraction, schemas, quotas, cost ledger, prompt assembly, fake provider | 2 | platform, audit |
| `resumes` | upload, parse (worker), extraction drafts, confirm flow | 2 | storage, ai, profile |
| `applications` | applications, immutable versions, status machine, draft generation, claim mapping | 3 | profile, jobs, ai |
| `approvals` | approval ledger, canonical serialization/hash, consume, invalidation, handoff | 3 | audit, applications (read interface only) |
| `intelligence` | tech feed items, ranking, summaries, digest | 4 | sources framework, ai |

Dependency rules (enforced in CI by an import-boundary check, tool to be chosen at implementation; the rule list is what matters)
1. Direction is `api -> service -> repo -> db`. Routers contain no query logic. Other modules call a module only through its `service` interface, never its `repo` or `models`, with one exception: read-only reporting queries owned by `admin`.
2. `matching` imports nothing from the project. It is unit-testable with golden vectors (FR-MATCH-1.2) and property-testable (FR-MATCH-3.3).
3. Source adapters import only `sources.interface` and `platform.safe_http`. They cannot import `jobs.repo`, `identity`, `approvals` or the DB session (FR-SRC-2).
4. Capability separation (FR-APR-7): `ai`, `sources` adapters, `queue` handlers and anything under `app/worker/` must not import `approvals.consume`, `approvals.service`, or any outbound function. Enforced by (a) the import-boundary check, (b) database roles: only the `app_api` role has EXECUTE on the gate SQL functions (`DATABASE_SCHEMA.md` sections 2.4 and 8.3), and those functions are owned by a NOLOGIN, non-superuser, non-BYPASSRLS role, and (c) the context proof (DATABASE_SCHEMA 2.5): every gate, session, token and account-status function requires an HMAC minted with `K_gate`, a secret only the API process holds (the worker never has it). A compromised worker or model-driven path therefore cannot consume an approval even if code boundaries were bypassed, and SQL-only access to the API role cannot either.
5. Statuses `approved`, `handed_off`, `applied_confirmed` are written only by the gate database functions (owner role `gate_owner`), invoked from `approvals.service`. The generic status endpoint rejects them, and a trigger that tests `current_user` (not a GUC) plus a status state machine prevents writes by anyone else, including `app_api` (FR-APP-1.3, DATABASE_SCHEMA 8.1). `app_api` and `app_worker` have no INSERT/UPDATE/DELETE on `approvals` or the audit tables.
6. Every user-owned query takes an explicit `user_id` through a `TenantScope` object obtained from the request context. A repo method that does not accept a scope for a user-owned table fails the CI lint test (ADR 0004).

Frontend (repo layout and tooling: ADR 0009)
- React 19 + TypeScript strict + Vite + Tailwind 4. Feature folders mirror backend modules (`auth`, `profile`, `jobs`, `admin`).
- One API client module: sends `credentials: same-origin`, attaches `X-CSRF-Token`, parses the error format (`API_SPEC.md` 1.5), and exposes typed request functions. No tokens in `localStorage` or `sessionStorage` (FR-AUTH-3.1).
- Every data view uses one shared state component set for loading, empty, stale, error-with-retry and partial-failure (FR-UX-2). Descriptions render from server-sanitized structures, never `dangerouslySetInnerHTML` (FR-SRC-7).
- Routing guard is UX only. All authorization is server-side.

## 5. Data flows

### 5.1 Register and verify (FR-AUTH-1, FR-AUTH-2, FR-PRIV-3)
1. SPA `POST /auth/register` with email, password, accepted policy versions.
2. API validates (length, local breached/common list), always computes an Argon2id hash (so timing does not reveal existence), and returns the same `202` body whether or not the email exists.
3. Registration is invite-only until NFR-PRIV-4 passes (`REGISTRATION_MODE`, mirrored in `system_settings`). The API calls the definer `user_register` with a context proof (DATABASE_SCHEMA 2.5, 3.6); inside one transaction it checks the mode and the invite and, for a valid invite and a new email, inserts `users` (unverified) + `policy_acceptances` + a hashed one-time verification token; in the same transaction the API enqueues `send_email` with the raw token sealed to the worker (step 4). The context proof for this presession call binds only values computed in this request from the request body (normalized email, verification-token hash), never values read back from the database or a GUC (5.2 item 5, N-2). The API role has no INSERT on `users`, `sessions` or `one_time_tokens`. Existing email: enqueue an "you already have an account" email to that address; no row is created. Invalid or missing invite, or closed mode: nothing is created or sent, same `202` and equal work.
4. Sealed secrets (N-1, DATABASE_SCHEMA 6.1): no table an application role can read ever holds a raw one-time token (verify, reset, deletion status) or a full emailed link. The API generates the token, passes only its SHA-256 to the definer, and seals the plaintext `{v, job_id, template, user_id, recipient_email_normalized, token, issued_at}` to the worker's public key with a libsodium sealed box (PyNaCl `SealedBox`, ADR 0009); the `background_jobs` row stores that ciphertext in `sealed_secret` plus non-secret ids in `payload`. The API holds only `EMAIL_SEAL_PUBLIC_KEY`; the worker alone holds `EMAIL_SEAL_PRIVATE_KEY` (S4, worker environment only, 7.9). The worker opens the box in memory, checks that the plaintext's job id and template match the row, that its `user_id` equals `payload.user_id` exactly (both absent or both equal) and that `issued_at` is within the template's maximum age (1 hour for reset, 24 hours otherwise) and close to the row's `created_at` (otherwise the job goes `dead` and nothing is sent), resolves the recipient through the definer `email_recipient_lookup` (returns only `id, email, status, email_verified`), applies the per-template eligibility rule (verify: active and unverified; reset: active; already-registered notice: any existing account; deletion status: `deletion_requested`; DATABASE_SCHEMA 6.1), builds the link, sends, and nulls `sealed_secret` in the same statement that moves the row to a terminal state; terminal rows keep no ciphertext. Forgot-password and resend enqueue a sealed job whether or not the account exists, and the worker drops it when no eligible account has the sealed address (equal work, no existence signal).
5. Worker sends mail. The emailed link puts the token in the URL fragment (`https://app/verify-email#token=...`), so it is not sent to servers, proxies or third parties via `Referer`; the SPA reads and clears it and posts it to `/auth/verify-email`. The token row is consumed inside a definer function with a compare-and-set (`consumed_at IS NULL AND expires_at > now()`), which also revokes the user's sessions. The password-reset link works the same way. In local and CI environments the email adapter is the `outbox` table/Mailpit; the `outbox` adapter is DEV-ONLY: allowed only when `APP_ENV` is `development` or `test`, and the process refuses to start with it when `APP_ENV` is `staging` or `production` (7.9). The dev outbox is the only place a full link is stored and is the documented development/test-only exception to step 4; the no-token database test (SEC-DB-17) runs with the `smtp` adapter against Mailpit.

### 5.2 Login, session, request authorization (FR-AUTH-3, FR-AUTH-5, NFR-SEC-1)
1. `POST /auth/login`: uniform error for any failure; rate limit keyed on the submitted normalized email (whether or not the account exists) and, only when the trusted-proxy secret header is verified, on IP /64 (API_SPEC 1.7); the user row is fetched with the pre-auth definer `auth_lookup_user` (with a presession context proof, so SQL-only access cannot dump password hashes); verify hash (dummy hash with identical Argon2 parameters when the account is unknown, as the FastAPI tutorial advises for timing). Hashing runs off the event loop behind a global semaphore (2 to 4 concurrent), so a flood queues or returns 429/503 instead of exhausting memory (Argon2id at 19 MiB x N concurrent).
2. Success: new random session token, only its SHA-256 stored by the definer `session_create` (proof binds the user, the new session id and the token hash); cookie `__Host-session` set (section 7.1). Response includes the CSRF token (section 7.2). Re-auth (`POST /auth/reauth`) verifies the password in the API and then calls `session_set_reauth` with a session proof.
3. Each request, in this order and inside ONE request transaction (M-2): (a) open the transaction; (b) look up the session by token hash through the definer `session_lookup` (the API role cannot read token-hash columns; no GUC or proof needed), which also enforces idle and absolute expiry on the database clock; (c) build the immutable `RequestContext(user_id, role, session_id, email_verified, reauth_at)` from the returned row (`reauth_at` is the only field a request may later replace, with the value `session_set_reauth` returns, item 5); (d) `set_config('app.user_id', :uid, true)` and `set_config('app.session_id', :sid, true)` from that context (7.3); (e) only then slide the idle window through `session_touch(p_ctx)` with a session proof minted from the context (at most once a minute to limit writes). The GUCs must be set before `session_touch` because `ctx_verify` requires the proof's user and session to equal `app.user_id`/`app.session_id`; calling it earlier, or in a different transaction (transaction-local GUCs are gone), returns `ctx_invalid` (APR-T-70).
4. Each route declares its policy via a dependency (`public`, `session`, `verified`, `verified+reauth`, `admin`, `admin_reauth`; code identifiers `verified_reauth`, `admin_reauth`). A test enumerates `app.routes` and fails when a route has none (NFR-SEC-1.1).
5. Context proof: for each call to a proof-checked definer function the API mints `p_ctx = HMAC(K_gate, msg)` immediately before the call, where `msg` is the length-prefixed, fixed-order encoding of `key_id, op, user_id, session_id, reauth_at, subject, exp` (60 s validity; DATABASE_SCHEMA 2.5, golden vectors in TEST_STRATEGY). Minting source (N-2): proofs are minted ONLY from the request-scoped principal held in memory (the immutable `RequestContext` built from the `session_lookup` result at authentication; within the request `reauth_at` may only be replaced by the value `session_set_reauth` returned) plus route parameters; never from a GUC (`current_setting`) or a database re-read. The GUCs are set from that principal and never read back by `ctxproof`; the post-rollback denial path re-sets them from the same in-memory principal. So SQL injected into a request that switches `app.user_id`/`app.session_id` to another user's ids makes the next proof-checked call fail with `ctx_invalid` (APR-T-68). Proofs are never logged and are sent only as bound parameters.

### 5.3 Source ingestion (FR-SRC-*, FR-DISC-*)
1. The worker loop's inline schedule runs ingestion for each enabled source directly (app_worker has no INSERT on `background_jobs`; ADR 0005 amended) whose `next_run_at <= now()`, respecting the register's minimum interval. The unique key `(job_type, source_id, window)` makes the insert idempotent so a restarted worker never duplicates (NFR-REL-3).
2. Handler loads the register entry, refuses if it is incomplete or disabled, calls `adapter.fetch()` through the SSRF-guarded client with the register's host allowlist.
3. `adapter.normalize()` yields `NormalizedJob` objects. Description HTML is sanitized server-side to a restricted structure (FR-SRC-7). URLs are validated (https only for listing and apply URLs; the host of `canonical_url` and `apply_url` must be an exact member of the source's `listing_hosts`, otherwise the item is quarantined with `url_host_not_allowed`, and the database trigger `jobs_url_host_check` enforces the same rule on every insert or update, N-4); no logo/image URLs are stored; email addresses and phone numbers are stripped from stored text; the raw description HTML is not stored, only its hash; invalid items are quarantined with a reason (poison items are not retried forever).
4. `jobs.service.upsert_normalized()` upserts on `(source_id, source_job_id)`, updates `last_seen_at`, skips tombstoned postings, and maintains the "not seen for N refreshes" counter.
5. A `source_runs` row records counts, partial failures, and errors. On total failure existing jobs stay visible and the source's `last_success_at` ages, which drives the stale indicator (FR-SRC-4).
6. Kill switch: disabling a source sets `enabled=false`; job queries join on `sources.enabled` so hiding takes effect immediately (well under one minute, FR-SRC-5.1), and the scheduler no longer enqueues.

### 5.4 Search, match and view (FR-DISC-4, FR-MATCH-*)
1. `GET /jobs` builds a parameterized query: full-text on a generated `tsvector`, btree filters, keyset pagination on `(sort_key, id)` (ADR 0008). User state (`saved`/`dismissed`) is joined for the calling user only.
2. Fit and eligibility are computed by the pure `matching` functions from the confirmed profile snapshot and the job. Results are cached in `match_results` keyed by `(user_id, job_id, algo_version, profile_revision, job_raw_hash)` and stored with algorithm version (FR-MATCH-1.3).
3. Default sort is `posted_at desc`. "Sort by fit" ranks the filtered candidate set capped at 500 rows (documented limitation, section 12). Eligibility is returned beside fit; the client may not hide `ineligible` without a warning (FR-MATCH-3.1).

### 5.5 Export and deletion (FR-PRIV-1, FR-PRIV-2)
- Export (Phase 1): `GET /me/export` (requires re-auth within 5 minutes) streams a JSON document assembled by each module's `export_user_data(scope)` hook. Rate limited, owner-only. From Phase 2, becomes an async worker job writing to private storage with a signed URL once files are included.
- Deletion (one flow, identical to DATABASE_SCHEMA 6.3; H-2, M-7): requires recent re-auth. The API calls `user_set_status('deletion_requested', ...)` with a reauth proof; in one transaction that revokes all sessions, sets the status, creates the `deletion_requests` row (`queued`, with a status-token hash for EP-PRIV-05) and audits the request; in the same transaction the API enqueues the `deletion_status` `send_email` job (payload: template, user id, request id) carrying the raw status token sealed to the worker (5.1 step 4; never stored in readable form), then enqueues `delete_account` with the request id only. The deletion-status email is sent before the purge (one rule, DATABASE_SCHEMA 6.3 step 4): `delete_user` does not claim a request while that mail job is queued or running, so the purge never cancels it, capped at 24 hours after the request. The `delete_account` job has `max_attempts = 30` (set per job type in the database; the API cannot change it) and retries `not_eligible`/`rate_limited` with a fixed 1-hour backoff, so it outlasts grace plus the 24-hour mail wait and completes the deletion without owner action. After the grace period (default 60 minutes, `system_settings`), the worker calls `delete_user(p_request)`, which derives the user from the request, requires `status = 'deletion_requested'`, no live session and no pending deletion-status mail (or the 24-hour cap passed), claims the request single-use (`queued` to `purging`), applies a per-hour rate limit, deletes every database row of the user in explicit dependency order in that one transaction (no GUC bypass, no reliance on FK cascades), and marks it `completed`. The module `delete_user_data` hooks handle only non-database artifacts (Phase 2 storage objects, deleted after the commit by a retried follow-up job). The worker appends the completion to a deletion ledger stored outside the database so a restore from backup can re-apply deletions (replayed through the owner CLI); manual `pg_dump` copies are disclosed as outside this mechanism. Target completion within 24 h of request; SLA published is 30 days (NFR-PRIV-3). A stale-deletion monitor (definer `deletion_sla_status`, counts only) runs with every `purge_expired` job and logs the WARNING event `deletion.sla_stale` when a request is still queued more than grace + 24 h after it was made, stuck in `purging`, or `failed` (DATABASE_SCHEMA 6.3). A test asserts no rows keyed to the user remain (FR-PRIV-2.3).

### 5.6 Approval and handoff (Phase 3; FR-APR-*, FR-APP-5)
1. User edits a draft; each save inserts an immutable `application_versions` row (optimistic concurrency via base version). The destination is stored on the version, which is the single source of truth; `applications.destination_url` is a mirror checked equal in the gate. The default destination is the job's listing `canonical_url`; a licensed `apply_url` or a user-entered employer URL is used only after an explicit user action (M-13). All destinations pass the URL validator and the `safe_https_url` domain CHECK (https, no userinfo, no IP literal, port 443, punycode host), and the UI shows the punycode host before approval. When a version is created with a listing-derived destination (`listing_canonical_url` or `job_apply_url`), the API and the trigger `application_versions_destination_check` re-check that it equals the job's current URL and that its host is still in the source's `listing_hosts` (N-4, APR-T-69).
2. `GET /applications/{id}/approval-preview` returns exact content, attachments and destination as plain text and a `preview_hash`.
3. `POST /applications/{id}/approvals` (session + CSRF + mandatory re-auth within 5 minutes): the API locks the application row, recomputes the canonical content hash from stored rows and rejects (after rolling back, then recording the denial) if it differs from `preview_hash` or if unsupported claims are unresolved; it then calls `approvals_create` with a reauth context proof; the function runs as `gate_owner`, verifies the proof, locks the application, first resets any expired live approval (reset-if-dead), re-checks status/version/destination/claims/re-auth in the database, computes `expires_at` from `clock_timestamp()` with a clamped TTL, inserts the `approvals` row, sets the application to `approved` and appends `approval.created`.
4. Any edit to destination, documents, answers or version, and any Phase 2 resume replace/delete that affects an attached document, calls `approvals_invalidate` under the application lock in the same transaction as the edit: live approvals get `invalidated_at`, the application returns to `ready_for_review`, audit `approval.invalidated`. Expired or revoked approvals also reset a stale `approved` status to `ready_for_review` (derived on read via the effective-status view and persisted by `approvals_reset_if_dead` on read and on consume denial).
5. `POST /approvals/{id}/handoff` calls `approvals_consume`: in one transaction it locks the application row, then the compare-and-set `UPDATE ... WHERE consumed_at IS NULL AND revoked_at IS NULL AND invalidated_at IS NULL AND expires_at > clock_timestamp() AND content_hash = :hash` additionally joined to the live application row (status `approved`, current version, job id, destination all equal to the approval binding), sets `handed_off`, appends `approval.consumed` and returns the destination. Business denials are returned as an outcome (not raised) and audited in the same transaction, together with any status reset (one rule, DATABASE_SCHEMA 6.2). Only denials decided in Python before any gate function ran (hash mismatch against `preview_hash`, 404 from the scoped lookup, missing re-auth) are audited after the business transaction rolls back, through `gate_record_denial` in a new short transaction on the same connection that re-sets the context; never from a second connection while holding locks. Every gate function locks the application row first (DATABASE_SCHEMA 2.6).
6. The SPA opens the employer page with `noopener,noreferrer`. Only `POST /applications/{id}/confirm-applied` (explicit user action, re-auth) calling `gate_confirm_applied` sets `applied_confirmed`. Leaving `handed_off` or `applied_confirmed` goes only through `gate_transition_out` with an explicit allowed set (DATABASE_SCHEMA 8.1).
Details: ADR 0006 and `DATABASE_SCHEMA.md` section 8.

### 5.7 Resume ingestion and AI (Phase 2, summary)
Upload goes API -> private bucket via a server-checked content signature and size cap; parsing runs in the worker as a child process with an empty environment (no secrets), no DB handle, pipe-only IO and rlimits (CPU, memory, file size, time), returning schema-validated JSON that the worker parent writes; extraction output is schema-validated and stored as `draft` facts that never reach matching until the user confirms. The `ai` module is the only caller of the Claude API, exposes no tools that write or send, enforces quotas and timeouts server-side, and records cost per call.

## 6. Trust boundaries

| # | Boundary | Untrusted side | Controls |
|---|---|---|---|
| TB-1 | Browser to edge/API | everything from the client, including the user's own input | TLS and HSTS, Pydantic validation with size limits, session + CSRF, Origin/Fetch-Metadata check, CORS allowlist, rate limits, security headers/CSP |
| TB-2 | API/worker to Postgres | the app-role SQL session itself is treated as potentially attacker-controlled (SQL injection, leaked credential) | three login roles (`app_migrator` used only by the release step and the owner CLI, `app_api`, `app_worker`) plus NOLOGIN definer-owner roles with a complete privilege matrix (DATABASE_SCHEMA 2.1), parameterized queries only, RLS backstop on user-owned tables (protects against bugs, not against a SQL-level attacker; residual D-013), no direct write access to approvals, audit, sessions, tokens or users for app roles, column grants hiding password and token hashes, context proof on every identity/gate write (2.5) minted only from the in-memory request principal, raw one-time tokens only as worker-sealed ciphertext (5.1 step 4), rate-limit counters writable only through definers, hardened definer template (`search_path = pg_catalog, pg_temp`) |
| TB-3 | Worker to job sources | all fetched payloads | register allowlist, https only, SSRF guard (resolved-IP checks on every hop), size/time caps, schema validation, HTML sanitization, text never executed or interpolated into instructions |
| TB-4 | API/worker to model provider (Phase 2) | model output; prompt content from resumes/jobs/feeds | provider abstraction, labelled untrusted data blocks, Pydantic-validated output, one retry then fail closed, no side-effect tools, quotas, kill switch, no raw content in logs |
| TB-5 | Upload to storage and parser (Phase 2) | file bytes and names | content-signature check, size cap, opaque object keys, parser runs as a child process of the worker with empty env, no DB handle, pipe IO and rlimits, private bucket, signed URLs <= 5 min |
| TB-6 | AI/worker/adapters to approval gate | any code path that is not a direct authenticated user action | import-boundary check, DB-role-restricted consume function, no approval creation from model output, jobs or imports |
| TB-7 | Admin plane | admin users (still a role of ordinary accounts) | `admin`/`admin_reauth` policy per route with negative tests, admin accounts only via CLI allowlist, admin routes disabled in staging/production until TOTP exists, audit of every admin action, no read of resume/draft content without break-glass (Phase 5) |
| TB-8 | API/worker to email provider | outbound only | worker-only credential and worker-only sealing private key, templates contain no sensitive content beyond one-time links, links assembled in worker memory only |

Untrusted-content rule: anything crossing TB-3, TB-4, TB-5 is data. It is stored, displayed through safe renderers, and passed to models only inside delimited, labelled blocks. It never selects tools, URLs to fetch, or approval actions.

## 7. Cross-cutting design

### 7.1 Authentication and session (decision: ADR 0003)
- Self-hosted. Password verification with Argon2id via `pwdlib` (the library the FastAPI security tutorial currently recommends; its `PasswordHash.recommended()` default must be checked against the floor below). Parameters at or above the OWASP minimum (for example 19 MiB memory, 2 iterations, parallelism 1) and benchmarked on the chosen host; the numbers are stored with the hash so they can be raised later with rehash-on-login.
- Server-side opaque sessions. Token: 32 bytes from `secrets.token_urlsafe`. Database stores only `sha256(token)`. OWASP's session guidance asks for at least 64 bits of entropy (128 recommended for custom ids), a CSPRNG, and optionally hashed storage; this meets all three.
- Cookie: `__Host-session`, `HttpOnly; Secure; SameSite=Lax; Path=/`, no Domain. `__Host-` requires Secure, no Domain, and Path=/. Lax rather than Strict so that links from verification emails and external pages land in a logged-in state; CSRF protection does not rely on SameSite (7.2).
- Timeouts, enforced server-side (OWASP: idle and absolute both server-enforced): idle 30 minutes sliding, absolute 8 hours, both configurable. These are conservative proposals; the owner may relax them. Deletion, data export, password change, `confirm-applied`, every admin write and (Phase 3) approval creation also require re-auth within the last 5 minutes (`sessions.reauth_at`); failed re-auth shares the login failure counter. All sessions are revoked on password change/reset, email verification, suspension and deletion request.
- Argon2id work is bounded: a global semaphore (2 to 4) wraps hashing, it runs in a worker thread off the event loop, and the dummy hash used for unknown accounts has the same parameters as real hashes.
- Session rotation on privilege change: a new session id is issued at login and the old id destroyed; password reset revokes every session of the user (FR-AUTH-4.2) and is audited inside `password_reset_complete` through `audit_append_identity`; logout calls `session_revoke` for the current session, which sets `revoked_at` (the row is kept until purge, so a replayed cookie gets `401`) and audits `auth.logout` (FR-AUTH-3.2, L-a, L-b).
- Unverified users can log in and see only the verification screen; verified-only routes return `403 EMAIL_NOT_VERIFIED`.
- JWT is not used: nothing needs stateless cross-service verification, and server-side revocation is a requirement.

### 7.2 CSRF (FR-AUTH-5)
Layered, following the OWASP CSRF cheat sheet:
1. Fetch Metadata and Origin: for unsafe methods (`POST/PUT/PATCH/DELETE`) reject when `Sec-Fetch-Site` is `cross-site`, or when `Origin` (fallback `Referer`) is absent/`null`/not in the configured allowed-origin list. Missing headers are not treated as same-origin.
2. Signed token: `X-CSRF-Token` header required on authenticated unsafe requests. Token = HMAC-SHA256(server secret, session id) (signed double-submit variant bound to the session, so cookie injection cannot forge it). It is returned in the login response and `GET /auth/session`, kept in memory by the SPA.
3. Unauthenticated unsafe endpoints (register, login, forgot, reset, verify): Origin/Fetch-Metadata check plus JSON-only content type (`application/json` required, so a plain HTML form cannot send it).
4. SameSite=Lax as defense in depth only. State changes never use GET.
5. CORS allows only configured origins; in same-origin deployment (7.8) the allowlist is empty.

### 7.3 Tenant isolation (ADR 0004)
Primary: `TenantScope` required by every repository function touching a user-owned table; the scope injects `WHERE user_id = :uid` (or the owning join path). Cross-user object ids return `404`, never `403`, to avoid existence leaks. Backstop: Postgres row-level security enabled on user-owned tables, with the policy `user_id = current_setting('app.user_id')::uuid`, set per transaction by the session dependency with `SELECT set_config('app.user_id', :uid, true)` and a bind parameter (never `SET LOCAL` with interpolation; session-level `SET` forbidden); every query runs inside an explicit transaction; unset means no rows. Tests cover a mid-request commit and rollback not leaking the setting to the next request on a pooled connection (DATABASE_SCHEMA 2.3). `users` is in the table registry like any other tenant table. The migrator role owns tables but, because RLS is FORCEd, does not bypass it (spike M1.1): owner CLI commands and data migrations set `app.user_id` per user or go through owner-role definers. The API and worker roles do not own tables. Pre-auth lookups (session by token hash, user by email, token verification) cannot rely on RLS, so they use narrow SECURITY DEFINER functions (DATABASE_SCHEMA 3.6). Views over user-owned tables are `security_invoker` so RLS applies to them (DATABASE_SCHEMA 2.3). Limit stated plainly: RLS keyed on a transaction GUC stops application bugs, not an attacker who can run SQL as the API role, who can set the GUC to any user and read or modify that user's ordinary rows; only proof-checked definer functions resist that attacker. For beta this residual is a PROPOSED owner decision (DECISIONS D-013) with a launch blocker to revisit (SECURITY B5-13). A CI test iterates the schema's user-owned table list (generated from a model registry) and runs the cross-user read/update/delete matrix for each (NFR-SEC-2.2). Whether RLS behaves correctly under the chosen host's connection pooling must be confirmed in milestone M1.1 (not yet verified).

### 7.4 Rate limiting (NFR-SEC-6)
Postgres-backed fixed-window counters (`rate_limit_buckets`) keyed by `(scope, key, window_start)`; no Redis. App roles have no privileges on the table: the API increments through the definer `rate_limit_hit` (increment-only, returns the count) and the worker purges through `rate_limit_purge`, so a SQL-level compromise cannot reset or delete counters to bypass a limit (DATABASE_SCHEMA 3.5). Classes: auth (per account and per IP), search, export, upload, ai. Exceeding returns `429` with `Retry-After`. The client IP is taken from the forwarded-address header only when the request also carries the shared-secret header (`X-Edge-Auth`, verified in constant time, to be confirmed in the M1.1 spike); without it per-IP limits are off and only per-account and per-normalized-email limits apply (stated, not silent). Limiter keys are HMACs under the S4 pepper, IPv6 aggregates to /64, login limits key on the submitted normalized email whether or not the account exists, register/resend/forgot also limit per target email, and re-auth failures share the login counter (API_SPEC 1.7); see 9.3 for the staging caveat.

### 7.5 Logging, errors, privacy (NFR-OPS-1, NFR-PRIV-2)
- JSON logs, one `request_id` per request (accepted from edge only if it matches a safe pattern, else generated), echoed in responses and error bodies.
- Logging is structured and allow-listed: each log call passes named fields from a per-event allow-list (request id, route template, status, duration, ids, error class and stable code, hash prefix). Request bodies, headers, query strings, emails, tokens and free text are never passed to the logger, so there is nothing to redact; regex redaction is a last-resort scrubber, not the control. Resume text, job text and prompts are never logged. A log-scrub test injects markers (emails, token-shaped strings, passwords, cookie values) through every endpoint and asserts none appear. `last_error`/`error_summary` columns store exception class and stable code only (DATABASE_SCHEMA 1).
- Database server logs never contain bind parameters (context proofs, token and password hashes are bound): `log_parameter_max_length = 0`, `log_parameter_max_length_on_error = 0`, `log_statement = 'none'` at server level; `log_min_duration_statement`, if enabled, logs placeholder statement text only. Set in the Compose `db` service and on the managed host. `log_parameter_max_length` and `log_statement` are superuser-context settings that no app role can change (no per-role setting is used; `ALTER ROLE` of them would need superuser and may fail on a managed host). `log_parameter_max_length_on_error` is user-settable, so it is also pinned per role, and the API and worker connection pools run `RESET ALL` (or `DISCARD ALL`) on every check-in: a session-level `SET` by injected SQL could otherwise affect later requests on the same pooled connection until it is reset (DATABASE_SCHEMA 2.1, SEC-DB-24, SEC-DB-27).
- Errors: one exception hierarchy mapped to the error format (`API_SPEC.md` 1.5). Unhandled exceptions return a generic 500 with the request id only.

### 7.6 Outbound fetch (SSRF, NFR-SEC-5)
One `safe_http` client: https only, host must match the register allowlist, `trust_env=False` (no proxy or CA settings from the environment), DNS resolved by the client, every resolved address must satisfy `ipaddress.is_global` and additionally not be an IPv4-mapped/NAT64 (64:ff9b::/96), 6to4 (2002::/16) or Teredo (2001::/32) address embedding a non-global IPv4 (positive allowlist, not a block list), connection made to the checked address (prevents rebinding between check and use), redirects followed manually and rechecked at each hop (max 3), response size and time caps, no cookies, fixed User-Agent that identifies the service as the source terms may require. It is the only way adapters reach the network (import rule 3).

### 7.7 Validation and encoding (NFR-SEC-3)
Pydantic v2 models with explicit max lengths on every string and collection, URL scheme allowlist validators, enums for closed sets, `extra="forbid"` on input models. SQL only through SQLAlchemy Core/ORM bind parameters; filter columns and sort keys are chosen from fixed maps, never interpolated. Output encoding is the SPA's default text rendering; sanitized descriptions are a restricted node tree (paragraph, list, emphasis, link with rel and scheme allowlist).

### 7.8 Same-origin by default
Cookie sessions need the SPA and API to be the same site (SameSite and CSRF design assume it). Free-tier staging hosts on different registrable domains would break that, so the default is the SPA host proxying `/api/*` to the backend with a rewrite (Vercel lists rewrites to external URLs as a `vercel.json` capability). The SPA always calls the relative path `/api/v1`. The same build works behind `api.<owned-domain>` in production by setting an API base URL and the CORS allowlist, because both hosts are then same-site. See section 9 and ADR 0007.

### 7.9 Configuration and secrets (NFR-SEC-7)
`pydantic-settings` reads environment variables. `APP_ENV` (development|test|staging|production) is REQUIRED with no default; missing or unknown values refuse startup. `LOG_LEVEL` is one of DEBUG/INFO/WARNING/ERROR. A startup check refuses to boot in non-development environments with default secrets, `DEBUG`, or missing required values. `.env.example` lists every variable with a safe placeholder. Production values live only in the host secret stores. Secret strength rule (staging/production): at least 32 characters, at least 16 distinct characters, no surrounding whitespace, no placeholder words (change-me, placeholder, example, secret, password, dev-only, test), and `CSRF_HMAC_SECRET` must differ from `LIMITER_PEPPER`; a present `MIGRATOR_DATABASE_URL` (any letter case) refuses API/worker startup. Separate secrets: session-CSRF HMAC key (`CSRF_HMAC_SECRET`), S4 limiter/invite pepper (`LIMITER_PEPPER`) (HMAC keys for rate-limit keys and invite codes), `X-Edge-Auth` shared secret, `K_GATE_CURRENT` (and `K_GATE_PREVIOUS` during rotation) for context proofs (API only; the worker must not receive it; startup refuses to boot the API without it and the worker with it), `EMAIL_SEAL_PRIVATE_KEY` (and `EMAIL_SEAL_PRIVATE_KEY_PREVIOUS` during rotation) for opening sealed email secrets (worker only; startup refuses to boot the worker without it and the API with it), `EMAIL_SEAL_PUBLIC_KEY` (API configuration, not secret, inventoried with its private half), email provider key, DB URLs per role. `app_migrator`'s credential exists only in the release step. Email adapter selection is validated at startup: the `outbox` (DEV-ONLY) adapter is allowed only when `APP_ENV` is `development` or `test` and is refused when `APP_ENV` is `staging` or `production`; `REGISTRATION_MODE=open` and `ADMIN_API_ENABLED=true` are refused in staging/production unless the corresponding release conditions are recorded (NFR-PRIV-4 via the interim operator attestation `PRIV4_RELEASE_CONDITION_PASSED=true`, see DECISIONS D-015; admin TOTP is a code constant until TOTP exists). OpenAPI (`/docs`, `/redoc`, `/openapi.json`) is served only in development and test and returns 404 in staging and production; the spec is shipped as a CI artifact instead. `X-Request-Id` from clients is accepted only if it matches `[A-Za-z0-9_-]{8,64}`; trusting it only from the edge (`X-Edge-Auth`) is deferred to P1-T10.

### 7.10 Time and ids
UTC everywhere in storage (`timestamptz`). Expiry decisions use the database clock (`clock_timestamp()`/`now()`), not the client or application server clock, so a skewed API node cannot extend an approval or session. Primary keys are UUIDv4 generated in the application (no sequential ids exposed).

## 8. Worker and queue (ADR 0005)

- Table `background_jobs` with `status`, `run_at`, `attempts`, `max_attempts`, `locked_by`, `locked_until`, `claimed_at`, `dedupe_key`. Claim with a single statement that selects due rows `FOR UPDATE SKIP LOCKED` and updates them (PostgreSQL documents `SKIP LOCKED` for queue-like tables where multiple consumers must not block each other).
- Handlers are idempotent. Retry: exponential backoff with full jitter and a cap; after `max_attempts` the job moves to `dead` and appears in the admin dead-letter list (NFR-REL-3.2).
- Visibility timeout via `locked_until`; a crashed worker's jobs become claimable again. Handlers must tolerate a duplicate run.
- Job types (Phase 1): `send_email` (payload: template and, when known, user id, plus the deletion request id for `deletion_status`; the token travels only in the sealed `sealed_secret` column, which is nulled on any terminal state, 5.1 step 4), `ingest_source`, `delete_account` (payload: deletion request id only; calls the `delete_user` definer function), `purge_expired` (calls `purge_expired_auth` for sessions, tokens and invites, `rate_limit_purge` for expired rate-limit buckets, and `retention_purge` for `auth_failure_events` older than 7 days, terminal queue rows older than 30 days and source runs older than 90 days; then `deletion_sla_status`, the stale-deletion monitor, 5.5). The worker role holds no `DELETE` on any of those tables. Later: `parse_resume`, `generate_draft`, `ingest_feed`.
- Worker transition guard (DATABASE_SCHEMA 6.1, M-3): a trigger restricts the worker role's queue updates to claim (`queued -> running`, or re-claim of an expired lease, attempts + 1, lease at most 15 minutes, `claimed_at` set by the trigger), lease renewal (only until `claimed_at + 2 hours`, the renewal cap), retry (`running -> queued`, `run_at` only forward and at most 1 hour ahead, only while `attempts < max_attempts`) and finish (`running -> succeeded | dead`, sealed secret NULL); a sealed secret can only be cleared, never set or replaced; terminal rows are frozen for the worker. The guard is deny-by-default: it applies to every role except the owner/migrator allowlist (`app_migrator`, `purge_owner`, `admin_owner`). `max_attempts` is set per job type by an insert trigger (`delete_account` 30, others 5) that the API cannot override. What a SQL-level compromise of the worker role can still do inside these rules is residual item (6) (14 item 5).
- Scheduler: the worker loop runs due periodic work inline on its schedule (it never enqueues jobs) with unique dedupe keys; there is no separate scheduler service.
- Concurrency: one worker process with a small thread pool initially. Database sessions are never shared across threads (SQLAlchemy sessions are not thread-safe; its documentation recommends one session per thread or task and separate sessions for each background job).

## 9. Deployment topology

### 9.1 Environments
| Environment | Purpose | Shape | Cost status |
|---|---|---|---|
| local | development, CI integration | Docker Compose (section 10) | none |
| staging | Phase 1+ exit evidence | Vercel preview/production project for the SPA; one backend container service (API) and one worker (or scheduled one-shot); managed Postgres free tier; no card | needs owner confirmation of each item (Q-1, C-4); nothing is created by this document |
| production | Phase 5+ | same shape on paid tiers; custom domain; private object storage; backups | blocked until owner authorization and Q-1 |

### 9.2 Components
- Vercel: serves the built SPA and applies security headers (CSP, HSTS, frame-ancestors, referrer policy, nosniff via `vercel.json` `headers`) and the `/api/*` rewrite. CSP notes (D10): verify early (M1.1) whether the React/Vite/Tailwind build needs inline styles and, if so, use hashes or a nonce rather than blanket `'unsafe-inline'` for scripts; `script-src` never allows inline scripts; no wildcard Vercel origins (`*.vercel.app`) in any directive; in production `connect-src` names `https://api.<domain>` explicitly (same-origin `'self'` suffices on the staging rewrite); `frame-ancestors 'none'`; `Referrer-Policy: no-referrer` or `strict-origin` so URL fragments and paths never leak. Previews should point at staging, never production data.
- Backend host (managed container platform, provider not yet chosen; selection criteria below): runs the API image and the worker image/command, injects secrets, provides health checks, release command for migrations, TLS, and log shipping. Criteria: free or low tier without a card for staging, native Postgres, background worker or cron support, region close to users, ability to deploy by image tag for rollback.
- Managed Postgres (provider-neutral, version current stable): daily backups, PITR if the tier has it, TLS required, separate roles created by a bootstrap migration/script, connection limit sized for API pool + worker pool.
- Private object storage (Phase 2): S3-compatible bucket, no public access, server-side encryption, objects keyed by random ids, access only through server-issued signed URLs of at most 5 minutes (NFR-SEC-9).
- Email: transactional provider with API or SMTP, credential in the worker only (A-2).

### 9.3 Edge and addressing
- Staging uses the rewrite. Consequences to verify in M1.1 before relying on them: that `Set-Cookie` with `__Host-` attributes passes through the rewrite intact; the proxy request timeout; and that the backend can identify the real client IP for rate limiting. Until verified, per-IP limits on staging are enabled only if the proxy can attach the shared-secret `X-Edge-Auth` header that the API verifies before trusting the forwarded address; otherwise they are off and only per-account and per-normalized-email limits apply (stated in `GET /meta/features` for non-production). This caveat is recorded as a risk, not as a verified fact.
- Production should prefer direct same-site addressing (`app.<domain>` and `api.<domain>`), which removes the proxy hop. This requires a domain purchase (owner authorization, C-4).
- Direct access to the backend host's default URL must not bypass controls: the API enforces the Host allowlist and treats any request without an allowed Origin as non-browser (still subject to session + CSRF header for unsafe methods).

### 9.4 Release, rollback, migrations (NFR-REL-4, NFR-REL-5)
1. CI builds one image tagged with the commit SHA and runs the full test suite against it.
2. Deploy: run `migrate` (migrator role; its credential is available only to this release step, not to the API or worker environments) then roll the API and worker to the new tag. Migrations follow expand/contract: a release never contains a migration incompatible with the previous release's code (DATABASE_SCHEMA 11).
3. Rollback: redeploy the previous image tag; because migrations were backward compatible, no downgrade is run in the normal path. Downgrade scripts exist but are rehearsed only on staging.
4. Production deploys require recorded owner authorization.

## 10. Local topology (Docker Compose; NFR-QA-4)

```
services:
  db       postgres (current stable), volume, healthcheck
  migrate  api image, command: alembic upgrade head, depends_on db healthy, restart: "no"
  api      api image, uvicorn --reload (dev), depends_on migrate completed
  worker   api image, command: python -m app.worker, depends_on migrate completed
  mailpit  local SMTP sink + web UI (dev email verification)
  web      node image, vite dev server, proxies /api -> api:8000 (same-origin like staging)
  minio    (Phase 2) S3-compatible local object storage
```
- One `.env` from `.env.example`; no real keys. The AI provider defaults to `fake` locally and in CI.
- Compose `test` profile runs pytest against a throwaway database; CI uses the same images (service containers or compose).
- The dev proxy keeps cookie and CSRF behaviour identical to staging, so same-origin bugs are caught locally.
- Playwright runs against the compose stack in CI.

## 11. Testing and CI hooks that the architecture depends on
- Route enumeration test (every route has a declared policy).
- Cross-user matrix generated from the model registry of user-owned tables.
- Import-boundary check implementing the rules in section 4.
- Migration test from empty and from the previous release tag; autogenerate drift check (Alembic's autogenerate does not detect everything, for example anonymous constraints, renames, or CHECK expression changes, so scripts are hand-reviewed and constraints are explicitly named).
- Catalog tests (roles, owner-role properties, no predefined-role membership, no parameter grants, the complete privilege matrix, column and function privileges, `prosecdef` functions with `search_path = pg_catalog, pg_temp` and no unqualified names in their source, TEMP revoked, TRUNCATE revoked plus statement triggers, triggers `ENABLE ALWAYS`, views `security_invoker`) and the tenant table registry test including `users`.
- Approval race test (parallel consumes, exactly one success per approval; pool sized near production), hash golden vectors, audit-chain verification, DB-permission test for audit immutability.
- Header test on staging; log-scrub test; SSRF suite for `safe_http`.
Ownership of test IDs is QA's (`docs/TEST_STRATEGY.md`).

## 12. Tradeoffs and rejected alternatives

| Decision | Chosen | Rejected | Why / cost accepted |
|---|---|---|---|
| Service shape | Modular monolith + worker (ADR 0002) | Microservices; serverless functions per endpoint | One developer; one transactional store; boundaries enforced in code. Cost: a bad module boundary is only caught by CI rules, and API and worker share a codebase. |
| Auth | Self-hosted session auth (ADR 0003) | Managed identity provider | Meets PRD enumeration, hashed tokens, server-side revocation without third-party sharing of user emails (C-4) or per-user fees. Cost: the team owns password storage, reset flows and MFA (Phase 5). Reversible: the `identity` module is the only consumer. |
| Session | Opaque server-side cookie | JWT in header | Revocation and logout invalidation are requirements; no cross-service verification needed. Cost: one DB read per request (indexed PK lookup). |
| Queue | Postgres `SKIP LOCKED` (ADR 0005) | Redis/Celery/RQ, cloud queues | One fewer service to pay for and secure. Cost: throughput ceiling (adequate for hundreds of users, tens of thousands of jobs); queue load shares the primary DB. Revisit with measured need. |
| Tenancy | Scoped repos + RLS backstop (ADR 0004) | RLS only; schema/db per tenant | RLS-only is hard to debug for a solo developer; per-tenant schemas add migration cost. Cost: two mechanisms, RLS adds a per-transaction `set_config(..., true)`; RLS does not stop an attacker with SQL access to the API role (D-013). |
| Search | Postgres full-text + btree (ADR 0008) | External search engine, vector DB | 10k jobs fits comfortably. Cost: weaker relevance ranking than a dedicated engine. |
| Sort by fit | Compute on a capped candidate set (500) | Materialize scores for all users x all jobs | Avoids millions of precomputed rows. Cost: ranking is approximate beyond the cap; limitation is shown in the UI. Revisit with measurement. |
| DB access | Synchronous SQLAlchemy 2 sessions, request-scoped | Async engine | Simpler testing, fewer pitfalls (SQLAlchemy documents one `AsyncSession` per task and recommends keeping sessions out of shared state). FastAPI runs sync handlers in a threadpool. Cost: lower peak concurrency per process; acceptable at beta scale (A-4). Revisit only with a measured bottleneck. |
| Same-origin proxy on staging | Rewrite `/api/*` | Cross-site API with `SameSite=None` | `SameSite=None` weakens CSRF defenses and is blocked by some browsers' third-party cookie policies. Cost: a proxy hop, and the IP/cookie pass-through risks listed in 9.3. |
| Approval enforcement | DB function + role grants + context proof + hash-chained audit (ADR 0006) | Application-only checks | A compromised worker/AI path or SQL-only access to the API role still cannot consume. Cost: more SQL to write and test, one more S4 secret to rotate. A compromised API process can still act as any user (stated in SECURITY RK-1). |

## 13. Phase mapping
- Phase 1 implements: `platform`, `audit`, `queue`, `identity`, `profile`, `sources` (+1 adapter: Jobicy, ADR 0010), `jobs`, `matching` (basic), `privacy`, `admin`; tables in `DATABASE_SCHEMA.md` sections 3 to 6; endpoints with Phase 1 in `API_SPEC.md`. The `approvals` ledger tables, owner roles and gate functions are designed now but migrated in Phase 3 (Phase 1 already creates the roles, the definer-function template and the catalog tests for identity/audit); `audit` is built in Phase 1 because admin actions and auth events need it.
- Phase 2 adds `storage`, `ai`, `resumes`, a second adapter, full eligibility.
- Phase 3 adds `applications`, `approvals`.
- Phase 4 adds `intelligence`.

## 14. Open items (essential only)
1. Phase 1 source: Jobicy (ADR 0010). Reading Jobicy's binding Terms of Service (HTTP 403 to agents) is a hard condition for ENABLING live ingestion and any public display, not for development; recorded in `docs/DECISIONS.md`. Phase 1 never creates a Jobicy account or API key.
2. Backend and Postgres providers are not chosen. Selection needs the owner's budget answer (Q-1) and provider documentation that was not fetched for this draft. Items marked "to verify in M1.1" in sections 7.3, 7.4 and 9.3 (RLS under pooling, cookie pass-through, shared-secret header via the rewrite, CSP inline styles) are assumptions until a spike proves them.
3. Session idle/absolute defaults in 7.1 are proposals the owner may change.
4. Audit subject-id treatment on erasure (U-9) is unresolved pending NFR-PRIV-4.
5. Residual under SQL-only compromise of the API or worker role: PROPOSED owner decision D-013 (accept for beta; launch blocker B5-13 to revisit proof-bound reads for applications, application versions and approvals). The residual list (DATABASE_SCHEMA 2.3, six items): (1) read and modify other users' ordinary rows (RLS GUC settable), and as the worker role use `email_recipient_lookup` as an existence/status oracle (for any email address: whether an account exists, its id, address, status and verification state); (2) append allowlisted non-approval audit events into any user's chain; (3) enqueue arbitrary background jobs (`app_api`); (4) inflate, but not reset, rate-limit counters; (5) write the G tables the worker is granted (`jobs`, `source_runs`, source health columns) within the `listing_hosts` constraint; (6) as the worker role, disrupt background work within the guarded queue transitions (finish any due job `succeeded` or `dead` without doing it, so a queued email or ingestion run is dropped; delay a job by at most `max_attempts` x (2-hour lease-renewal cap per claim + 1-hour backoff), 15 hours by default and 90 hours for `delete_account`), but not delete queue, `auth_failure_events` or `source_runs` rows except past retention through `retention_purge`, not set or replace a sealed secret, and not revive a terminal row; a dropped or delayed `delete_account` job is reported by the stale-deletion monitor. It cannot issue or obtain one-time tokens (proof plus sealed email secrets).

## 15. Sources actually fetched for this document (2026-10-11)
- FastAPI, Security intro: https://fastapi.tiangolo.com/tutorial/security/ (OAuth2/OpenID concepts; no built-in cookie session mechanism described).
- FastAPI, OAuth2 with Password and JWT: https://fastapi.tiangolo.com/tutorial/security/oauth2-jwt/ (pwdlib with Argon2 recommended; dummy-hash verification for unknown users; JWTs are signed not encrypted).
- SQLAlchemy 2.0, Session basics: https://docs.sqlalchemy.org/en/20/orm/session_basics.html (sessionmaker at module scope, session per request, short transactions, `expire_on_commit` suggestion, one session per thread/task; page marked as the older 2.0 docs, newer 2.1 docs exist).
- Alembic tutorial: https://alembic.sqlalchemy.org/en/latest/tutorial.html and autogenerate: https://alembic.sqlalchemy.org/en/latest/autogenerate.html (limitations quoted in sections 11 and DATABASE_SCHEMA 11).
- OWASP CSRF Prevention Cheat Sheet: https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html
- OWASP Session Management Cheat Sheet: https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html
- OWASP Password Storage Cheat Sheet: https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html (Argon2id minimums).
- PostgreSQL, SELECT (locking clause): https://www.postgresql.org/docs/current/sql-select.html (`FOR UPDATE SKIP LOCKED` for queue-like tables).
- Vercel, Project configuration: https://vercel.com/docs/project-configuration (the page lists `headers` and `rewrites` including external URLs; the proxy details in 9.3 were not verified).

Not fetched, therefore not cited and treated as assumptions: Postgres RLS and connection-pooling behavior, SQLAlchemy `with_for_update`, managed-provider documentation (any host, database, email, or identity provider), Vercel rewrite timeouts and header forwarding.
