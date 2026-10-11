# Security and Privacy: Threat Model and Controls

Status: draft v0.3 (2026-10-11), author: security-reviewer role, revised by the planning agent to apply remediation decisions D6-D10, then by the system-architect to apply the second security review (H-1, H-2, M-1 to M-13, L-1 to L-7) and the security re-review (N-1 to N-4, L-a to L-c, widened residual list; documentation only; no code modified). Supersedes the legacy single-user local-first `SECURITY_PLAN.md`, now archived at `docs/legacy-local-first/SECURITY_PLAN.md` (see section 19, finding F-1). Requirements: `docs/PRD.md`. Design: `docs/ARCHITECTURE.md` (ARCH), `docs/DATABASE_SCHEMA.md` (DB), `docs/API_SPEC.md` (API), ADRs in `docs/decisions/` (ADR). Sources: `docs/INTEGRATIONS.md`.

This document is a design-stage review. Nothing described here is implemented or tested yet. Every test ID below is PLANNED (status "not written") until a run is recorded in `docs/PROGRESS.md`. Nothing here claims that any control works, or that any legal obligation is met.

Reading guide: "MUST" items are launch-relevant. "UNVERIFIED" marks facts not read from a primary source. "UNRESOLVED" marks decisions the owner or counsel must make.

---

## 1. Scope, assumptions and method

- Target: multi-user SaaS (React SPA on Vercel; FastAPI API and worker on a managed container host; managed Postgres; private object storage from Phase 2; Claude API from Phase 2; transactional email). Phases per `docs/ROADMAP.md`.
- Budget is $0 until the owner answers Q-1 (PRD). Section 16 states what that means for security. Staging holds synthetic data only (PRD C-8); free-tier staging is not production.
- "Independent review" in this document means a fresh-context agent plus an owner spot-check (PRD section 4); the only truly external control is NFR-SEC-12.
- Method: STRIDE per trust boundary (TB-1 to TB-8 from ARCH 6), plus asset-centric data classification, plus invariant analysis of the approval gate (ADR 0006).
- Assumptions that, if false, change this model: A1 beta is invite-only (PRD A-1); A2 the owner is the only admin; A3 SPA and API are same-site (ADR 0007); A4 no payments; A5 users are mostly in Kenya or abroad seeking remote work, so personal data of people in Kenya is processed (see section 15).
- Not covered: physical security of the owner's laptop, owner's personal accounts (GitHub, host dashboards), provider-internal security.

## 2. Assets and data classification

| Class | Meaning | Examples | Handling rule |
|---|---|---|---|
| S4 Secret | Compromise gives access to systems or all users | DB URLs per role, session-CSRF HMAC key, email provider key, Claude API key, cursor-signing key, storage credentials, admin session, edge shared-secret (X-Edge-Auth), invite-code HMAC key, context-proof key `K_gate` (and its `gate_keys` mirror) | Host secret store only; never in repo, logs, client, error bodies, AI prompts. Rotation runbook (NFR-OPS-5) |
| P3 Sensitive personal | Harmful if exposed; likely special care under privacy law | Resume files and extracted text, draft cover letters and answers, profile (employment, education, salary, sponsorship need, relocation, countries), password hashes, session and one-time token hashes | Tenant-isolated, encrypted at rest by host, never logged, export and delete covered, no admin read without break-glass (FR-ADM-2) |
| P2 Personal | Identifies a person | email, display name, policy acceptances, saved/dismissed jobs, job reports (free text note), session coarse user agent, application statuses and history | Tenant-isolated, minimal logging (redacted), export and delete covered |
| P1 Pseudonymous operational | Linkable only through a mapping | `audit_principal_id` in audit rows, rate-limit bucket keys (hashed IP/account) | Mapping deleted on account deletion (ADR 0006); legal status UNRESOLVED (U-9) |
| O Operational | No personal data | source runs, queue rows with ids only, health, AI cost aggregates by day | Standard |
| G Global public-origin | Third-party job and feed data | jobs, tech items, source register | Untrusted content; license/attribution rules (INTEGRATIONS) |

Rules: (1) every column and object type gets an inventory entry with class, purpose, retention, location before it ships (NFR-PRIV-1; DB 11 rule 8). (2) Free-text user fields (`job_reports.note`, profile descriptions, application content) are P3 by default because users can type anything.

## 3. Actors and adversaries

| ID | Adversary | Capability | Main goals |
|---|---|---|---|
| ADV-1 | Anonymous internet attacker | Any unauthenticated request, scripted | Account takeover, enumeration, DoS, SSRF/XSS probing |
| ADV-2 | Authenticated malicious user (free account) | Valid session, own data, crafted ids and payloads | Read/modify another tenant, exceed quotas, forge approvals, abuse uploads and AI |
| ADV-3 | Malicious content author | Controls job posts, feed items, resume contents (a job poster, or a user uploading a hostile resume) | XSS, prompt injection, SSRF via URLs, parser exploits, poison data |
| ADV-4 | Compromised or malicious upstream source | Serves arbitrary payloads on allowlisted hosts | Same as ADV-3, plus redirect to internal hosts |
| ADV-5 | Supply-chain attacker | Malicious npm/PyPI package or CI action | Run code in build, API, worker or browser |
| ADV-6 | Insider/owner error | Owner or agent mistake (secrets in repo, wrong env, paid resource) | Leakage, cost, wrong deploy |
| ADV-7 | Compromised worker or model-driven code path | Code execution or logic bypass in worker/AI/adapter, with `app_worker` DB credential | Create/consume approvals, mark applied, read other tenants |
| ADV-8 | Database or host operator (provider) | Reads storage and backups | Out of scope to prevent; mitigated by minimization, documented as residual risk |

## 4. Trust boundaries and STRIDE

Boundaries as in ARCH 6. Columns: S spoofing, T tampering, R repudiation, I information disclosure, D denial of service, E elevation of privilege. Each threat names its control and planned test (test IDs defined in section 17).

### TB-1 Browser to edge/API
| STRIDE | Threat | Control | Test |
|---|---|---|---|
| S | Credential stuffing, account enumeration via register/login/forgot/resend; open signup abuse | Uniform responses and timing (dummy hash with identical Argon2 parameters), INVITE-ONLY registration until NFR-PRIV-4 passes, limiter keyed on submitted normalized email whether or not the account exists, per-target-email limits on register/resend/forgot, per-IP limits only when the rewrite shared-secret header verifies (D9), global Argon2 semaphore (2-4) off the event loop, breached-password list | SEC-AUTH-01..06, SEC-AUTH-09, SEC-AUTH-10, SEC-RL-05..07 |
| S | Session theft (XSS, network) | `__Host-session` HttpOnly Secure SameSite=Lax, HSTS, CSP, hashed tokens at rest; sessions revoked on suspend and on email verify; email verify/reset tokens carried in the URL fragment | SEC-SES-01..06, SEC-HDR-01, SEC-AUTH-11 |
| S | Session fixation | New id on login, pre-existing cookie ignored | SEC-SES-03 |
| T | CSRF on state change | Fetch-Metadata + Origin + HMAC token bound to session; JSON-only content type | SEC-CSRF-01..07 |
| T | Mass assignment (role, source, user_id) | Pydantic `extra=forbid`; `source` and `role` forced server-side | SEC-AUTHZ-06, SEC-AUTHZ-07 |
| R | User denies action; attacker erases traces | Audit chain for security events; request ids | SEC-AUD-01..05 |
| I | Cross-tenant IDOR; error/stack disclosure; user enumeration via 403 vs 404 | TenantScope + RLS; 404 for foreign ids; generic 500 | SEC-TEN-01..06, SEC-ERR-01 |
| D | Login lockout of a victim via failure counter; request floods; large bodies; Argon2 CPU exhaustion | Per-account limit is a known DoS trade-off (see risk RK-4); body limit 1 MB; rate limits; Argon2 semaphore; if the rewrite shared-secret header cannot be verified, per-IP limits are OFF and the limits are per-account and per-normalized-email only (stated openly; IPv6 aggregated by /64; limiter keys are HMACs with an S4 pepper; reauth shares the login failure counter) | SEC-RL-01..07 |
| E | Non-admin calls admin route; unverified user calls verified route | One declared policy per route, route-enumeration test | SEC-AUTHZ-01..05 |

### TB-2 API/worker to Postgres
| STRIDE | Threat | Control | Test |
|---|---|---|---|
| S | Worker connects as API role | Separate credentials per role; secrets separate | SEC-DB-01 |
| T | SQL injection | Bind parameters only; sort/filter keys from fixed maps | SEC-INJ-01..03 |
| T | Audit rows edited or deleted | `app_api`/`app_worker` hold no INSERT/UPDATE/DELETE on audit tables or approvals; audit written only through definers `audit_append` (per-caller action allowlist, scope derived from `app.user_id`, never `system` or `approval.*`) and one wrapper per owner role (`audit_append_gate`, `audit_append_identity`, `audit_append_admin`, `audit_append_purge`, `audit_append_cli`), each executable only by its owner role with its own allowlist (N-3); blocking trigger | SEC-AUD-02, SEC-AUD-03, SEC-DB-12, APR-T-49 |
| T | Direct writes to `users.role`, `email_verified_at`, `status` by a compromised app role | Column-level grants plus trigger: those columns change only via CLI/migrator or a definer function | SEC-DB-06 |
| S/E | SQL-level compromise of `app_api` (SQL injection, leaked credential) mints sessions, sets re-auth, issues tokens, registers accounts, dumps password hashes, or drives the gate by setting `app.user_id`/`app.session_id` | App roles hold no INSERT/UPDATE on `sessions`, `one_time_tokens`, no INSERT on `users`; every such write and `auth_lookup_user` goes through a definer that verifies a context proof `HMAC(K_gate, op, user, session, reauth_at, subject, exp)` minted only by the API process, and only from the request principal held in memory, never from GUCs or DB re-reads (DB 2.5; H-1, N-2); `user_set_status`/`session_revoke_all` are self-only; `delete_user` derives its target from a queued, aged request (H-2) | APR-T-59, APR-T-60, APR-T-68, SEC-DB-09, SEC-DB-13, SEC-DB-14, SEC-DB-15 |
| I/S | Same attacker reads raw verify/reset/deletion-status tokens (or full links) from the queue or any other readable table and takes over accounts | No app-readable table holds a raw token or link: the `send_email` job carries the token sealed to the worker's public key (libsodium sealed box, PyNaCl), the private key exists only in the worker environment, ciphertext is nulled on every terminal state; the dev outbox is DEV-ONLY (N-1, DB 6.1) | SEC-DB-17, APR-T-60, SEC-OPS-01 |
| T | Same attacker resets or deletes rate-limit counters to bypass brute-force limits | App roles hold no privileges on `rate_limit_buckets`; increments only through the increment-only definer `rate_limit_hit`, purge only through `rate_limit_purge` (owner `limiter_owner`) | SEC-DB-18 |
| T | A SQL-level compromise of `app_worker` stores job listings whose URL (the default application destination) points at an attacker host | Listing-host allowlist `sources.listing_hosts` checked at ingestion and by trigger `jobs_url_host_check`, and re-checked at application-version creation (N-4) | SEC-DB-19, APR-T-69 |
| I/T | Same attacker reads or modifies other tenants' ordinary rows by setting `app.user_id` (RLS keys on a settable GUC); appends allowlisted audit events; enqueues arbitrary jobs; inflates rate-limit counters; as `app_worker`, writes G tables | Not prevented (residual list, DB 2.3); stated, and accepted for beta only if the owner accepts D-013 (PROPOSED), with launch blocker B5-13; APR-T-60 asserts the residual explicitly so a change is noticed | APR-T-60 (RK-14, RK-15, RK-18) |
| I | Pre-auth lookups (session by token_hash, user by email, token verify) require broad SELECT | Narrow definer lookup functions; REVOKE SELECT on `password_hash` and token-hash columns from `app_api`/`app_worker`; `users` covered by the RLS registry test | SEC-DB-05, SEC-TEN-07 |
| I | `app.user_id` leaks across pooled connections | `set_config('app.user_id', :uid, true)` only (never `SET LOCAL` with interpolation); every query inside an explicit transaction; session-level `SET` forbidden; tests for mid-request commit and rollback | SEC-DB-07, SEC-TEN-04 |
| I | Missing `WHERE user_id` | RLS FORCE backstop, CI lint on repository scope | SEC-TEN-01..04 |
| E | App role owns tables (bypasses RLS) | Migrator owns objects; app roles do not | SEC-DB-02, SEC-TEN-05 |
| E | SECURITY DEFINER function misuse | Owner roles (`gate_owner`, `identity_owner`, `audit_owner`, `purge_owner`, `admin_owner`, `limiter_owner`): NOLOGIN, non-superuser, non-BYPASSRLS, no predefined roles; every function `SET search_path = pg_catalog, pg_temp` with schema-qualified references, `TEMPORARY` revoked, source lint for unqualified names; `REVOKE ALL ... FROM PUBLIC` then `GRANT EXECUTE` only to the grantees in DB 2.4; user derived from `current_setting('app.user_id')` and bound by the context proof (no `p_user` parameter); explicit ownership predicate in every statement (owner-role RLS policies are permissive); `expires_at` computed inside create from `clock_timestamp()` with clamped TTL; consume checks DB-side bindings (D6, M-1, M-3; resolves F-4, F-9) | SEC-DB-03, SEC-DB-04, SEC-DB-08, SEC-DB-10, APR-T-47, APR-T-49..52, APR-T-61 |
| E | `app_migrator` credential abused at runtime | Credential exists only in the release step, never in the running API/worker environment | SEC-SEC-06 |

### TB-3 Worker to job sources (SSRF/untrusted payloads)
| STRIDE | Threat | Control | Test |
|---|---|---|---|
| S | DNS rebinding or redirect to metadata/internal IP; proxy env vars redirect traffic | `safe_http`: https only, allowlist, per-hop resolved-IP check using an `is_global` allowlist that also rejects 6to4 and Teredo, connect to the checked address, `trust_env=False` | SEC-SSRF-01..10, SEC-SSRF-12 |
| T | Hostile HTML/URLs in job fields | Server-side sanitizer to node tree, URL scheme allowlist; emails/phones stripped from stored job text; raw HTML retained only as a hash | SEC-XSS-01..08 |
| I | Worker leaks secrets to source in headers | No cookies, fixed User-Agent, no credentials other than documented per-source key | SEC-SSRF-11 |
| D | Huge or slow responses, decompression bombs | Size and time caps, decompressed size cap, max redirects 3 | SEC-SSRF-08, SEC-SSRF-09 |
| E | Description text steers later AI step | Untrusted-data handling; no tools (section 12) | SEC-AI-01..08 |

### TB-4 API/worker to model provider (Phase 2+)
See section 12. Threats: prompt injection (indirect, via jobs, feeds, resumes), data exfiltration via links/images/markdown, cost abuse, schema break, provider-side retention of personal data (privacy, section 15).

### TB-5 Upload to storage and parser (Phase 2)
See section 10.

### TB-6 AI/worker/adapters to approval gate
See section 13. This is the highest-value boundary.

### TB-7 Admin plane
| STRIDE | Threat | Control | Test |
|---|---|---|---|
| S | Admin account takeover (single role flag on an ordinary account) | D8: admin accounts only via CLI allowlist; `admin_reauth` policy level (password re-entry <= 5 min) for every admin write; admin HTTP routes DISABLED in staging/production until TOTP exists (CLI-only administration until then); TOTP pulled forward to before any non-synthetic data (resolves F-6 by design) | SEC-ADM-04a..c |
| T | Admin edits a source to enable a not_permitted source, or edits `allowed_hosts` | DB CHECK constraint on `sources`, audit before/after hashes; `allowed_hosts` edits need a second confirmation and are audited | SEC-ADM-02, SEC-ADM-04c |
| R | Admin action without trace | Every admin action audited | SEC-AUD-04 |
| I | Admin reads user content | No such endpoint; admin audit `details` allowlist | SEC-ADM-01, SEC-ADM-03 |
| E | Admin sets roles via API | No such endpoint; role changed only by CLI/migration | SEC-AUTHZ-07 |

### TB-8 Email provider
Threats: password-reset link in email forwarded or intercepted; email content leaking data; sending abuse (spam relay via register/resend). Controls: tokens single-use, hashed, short expiry, carried in the URL fragment, held between API and worker only as ciphertext sealed to the worker (nulled on terminal job state, N-1); templates carry only one-time link; resend rate limits; worker-only credential; no user-controlled text in templates; the outbox email adapter is DEV-ONLY and startup refuses it in staging/production. Tests: SEC-AUTH-07, SEC-RL-03, SEC-LOG-03, SEC-OPS-01.

## 5. Authentication, authorization and tenant isolation

Controls are those of ARCH 5.1, 5.2, 7.1, 7.3 and ADR 0003/0004. Review additions are marked NEW.

Authentication (FR-AUTH-1..4, FR-AUTH-7)
- Argon2id via pwdlib, parameters at or above the OWASP minimum and benchmarked on the actual host; stored with hash for rehash. NEW: pin explicit parameters rather than trusting library defaults (ARCH 7.1 already flags this); test that a hash produced by the code meets the floor (SEC-AUTH-08).
- Password policy: 12 to 128 characters, common/breached list local (no third-party k-anonymity call without owner authorization, C-4).
- Enumeration resistance: same 202 body and similar work for new and existing emails; "already registered" email sent to the owner of the address. NEW: the equal-work property must cover the enqueue path (both branches enqueue one job) and be tested statistically with a tolerance, not asserted as exact (SEC-AUTH-02).
- Tokens (verify, reset, deletion status): 32 random bytes, SHA-256 at rest, single use via compare-and-set (deletion status: read-only, 60 days), expiry 24 h / 1 h, new token supersedes older, reset revokes all sessions and is audited inside `password_reset_complete` (L-b). NEW (N-1): no table an app role can read holds a raw token or full link in any job state; the queue holds only a sealed box openable by the worker's private key (SEC-DB-17).
- Account lockout trade-off: per-account failure limits allow an attacker to lock out a victim (RK-4). Mitigation: limit means delay (429 with Retry-After), not permanent lock; no account state change.
- Registration is INVITE-ONLY (or owner-only via a registration-disabled flag) until NFR-PRIV-4 passes; the uniform response is preserved for uninvited emails (SEC-AUTH-10).
- Hashing capacity: a global semaphore (2-4) around Argon2 hashing, executed off the event loop; the dummy hash for unknown accounts uses identical parameters (SEC-AUTH-09).
- Pre-auth lookups (session by token_hash, user by email, token verify) go through narrow definer functions; `app_api`/`app_worker` have no SELECT on `password_hash` or token-hash columns (SEC-DB-05). `users.role`, `email_verified_at` and `status` change only via CLI/migrator or a definer function (SEC-DB-06). Accounts, sessions, re-auth timestamps and tokens are created only by definer functions that verify a context proof (DB 2.5, 3.6; SEC-DB-09, APR-T-59/60).
- Sessions are revoked on account suspension and on email verification (SEC-SES-06).
- Email verify and reset tokens travel in the URL fragment so they do not reach server logs or Referer (SEC-AUTH-11).
- Roles: `user`, `admin`; role is never writable via API; admin accounts exist only via CLI allowlist. Admin HTTP routes are disabled in staging/production until TOTP exists (F-6, resolved by design).
- Re-auth (password re-entry within 5 minutes; shares the login failure counter) is mandatory for deletion, password change, approval creation (Phase 3) and `GET /me/export`; the PRD now marks it M for FR-APR-2 (F-8, resolved).

Authorization
- Every route declares exactly one policy (`public`, `session`, `verified`, `verified+reauth`, `admin`); CI test enumerates routes (SEC-AUTHZ-01).
- Object-level: repository functions require `TenantScope`; foreign ids return 404 identical to nonexistent (SEC-TEN-03).
- Function-level: negative test per admin route (SEC-AUTHZ-02), per verified route as unverified user (SEC-AUTHZ-03).

Tenant isolation (NFR-SEC-2, ADR 0004)
- Layer 1 repository scoping with CI lint; layer 2 RLS FORCE with `set_config('app.user_id', :uid, true)` (transaction-local; never `SET LOCAL` with string interpolation; session-level `SET` forbidden; every query inside an explicit transaction); layer 3 generated cross-user matrix run with RLS on and off.
- Review risks: (a) Transaction-local `set_config` with a pooler in transaction mode is unverified (M1.1 spike). Failure mode to test: a connection reused after a commit or rollback, including mid-request, must not carry `app.user_id` (SEC-TEN-04, SEC-DB-07). (b) SECURITY DEFINER functions run as their owner role (NOLOGIN, non-superuser, non-BYPASSRLS), so FORCE RLS applies, but each owner role has a permissive `USING (true)` policy on the tables it touches; therefore every definer function carries an explicit `user_id = v_uid` predicate in every statement (M-3) and APR-T-61 calls every gate function as user B with user A's ids (SEC-TEN-06; F-9 resolved by design). (c) Worker transactions that set `app.user_id` from a job payload: payload tampering requires DB write access, so equals ADV-7 scope; the worker role should only be able to act for users who have a queued job (cannot be enforced in RLS; accepted residual, RK-7). (d) Precise limit of RLS (H-1): RLS keyed on a transaction GUC stops application bugs, not an attacker who can run SQL as `app_api`/`app_worker`; such an attacker can read and modify the ordinary U/C rows of any user (user ids are enumerable, for example from `background_jobs.payload`). Proof-bound reads for P3-class tables (applications, application versions, approvals) would close the read side for the most sensitive data; for beta the residual is PROPOSED for owner acceptance as D-013 with launch blocker B5-13 (RK-14). Views are `security_invoker` so they add no bypass (M-2, APR-T-67).
- Tables classified G (jobs, sources) are readable by all verified users; ensure no P2/P3 data is ever placed in G tables (SEC-TEN-07 schema assertion: every table with a `user_id` column has RLS on, and no G table has a free-text user field).

## 6. Sessions and CSRF

Session (ADR 0003): opaque 32-byte token, SHA-256 stored, cookie `__Host-session; HttpOnly; Secure; SameSite=Lax; Path=/`, idle 30 min sliding and absolute 8 h, server-enforced; logout sets `revoked_at` through `session_revoke` (row kept until purge, L-a); reset revokes all; password change rotates and revokes others.

Review notes
- Idle slide is written at most once per minute; tests must cover expiry boundaries using a controllable clock (SEC-SES-04).
- `Cache-Control: no-store` on authenticated and auth responses (SEC-HDR-03).
- Staging rewrite risk: cookie attributes through the Vercel rewrite and client IP pass-through are UNVERIFIED (ADR 0007 spike). The rewrite adds a shared-secret header that the API verifies before trusting any forwarded IP (confirmed in M1.1); without it, per-IP limits are off (NFR-SEC-6.3). If `__Host-` cookies do not survive, do not weaken to a `Domain` cookie to "make it work"; escalate (blocker B1-3).
- No tokens in `localStorage`/`sessionStorage`; the CSRF token is held in memory only (SEC-SES-05 static check on frontend source).

CSRF (FR-AUTH-5): layered as in ARCH 7.2. Review points: missing `Origin` and `Sec-Fetch-Site` is rejected for unsafe methods (non-browser clients must send the CSRF header and an allowed Origin; document that scripted API clients are not supported in beta). Safe-method endpoints that return sensitive data (`GET /me/export`) enforce `Sec-Fetch-Site: same-origin` (API 4). Tests SEC-CSRF-01..07 include cross-origin form POST, fetch with credentials, missing token, token from another session, `Origin: null`, multipart/text-plain content type, and GET-with-side-effects scan.

CORS: allowlist empty in same-origin deployment; credentials never combined with wildcard (SEC-CSRF-06).

## 7. Input validation, XSS and output encoding

- Server: Pydantic v2 with explicit max lengths and `extra=forbid`; URL fields http/https only.
- Job and feed descriptions: sanitized server-side to a restricted node tree (paragraph, list, emphasis, link with rel and scheme allowlist). No raw HTML path to the DOM; ESLint ban on `dangerouslySetInnerHTML` and a CI grep (SEC-XSS-06).
- Links from untrusted content: `rel="noopener noreferrer nofollow"`, `target=_blank`, scheme allowlist applied at render as well as at ingest (a stored bad URL must still not execute) (SEC-XSS-04).
- Remote images from untrusted text are never auto-loaded (img-src policy; also prevents exfiltration via image URL); company logos only if proxied or explicitly allowed (decision needed: INTEGRATIONS lists `companyLogo` URLs from third parties; loading them from the browser leaks user IP/Referer to arbitrary hosts. Decision (D10): `company_logo_url` is removed from `NormalizedJob`; no logos are stored or rendered in Phase 1) (SEC-XSS-05, F-10 resolved).
- CSP (production): `default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`. No `unsafe-inline` for scripts. Tailwind 4 builds static CSS, so style inline allowance should not be needed; verify early (including React inline `style` attributes) with the production build (SEC-HDR-01). No wildcard Vercel origins are allowed in any directive; in production `connect-src` adds `api.<domain>` explicitly.
- Also: HSTS, `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin` or stricter, `Permissions-Policy` minimal, `Cross-Origin-Opener-Policy: same-origin`. Header test runs against staging (NFR-SEC-4).
- XSS corpus fixtures: script tags, event handlers, `javascript:`/`data:` URLs, SVG, mXSS payloads, Unicode bidi in titles, oversized and nested HTML, in title, company, location, description, URL fields. Playwright asserts no execution and no navigation (SEC-XSS-01..03, FR-SRC-7.2).
- Bidi/homoglyph and look-alike text in company names can mislead users; display raw source name alongside source attribution; accepted residual (RK-9).
- Download/export content type `application/json` with `Content-Disposition: attachment` and nosniff (SEC-XSS-08).

## 8. Injection (SQL and others)

- SQL only via SQLAlchemy bind parameters; sort/filter keys from fixed maps; full-text via `websearch_to_tsquery` with a bound parameter (SEC-INJ-01..03 include fixtures in every filter parameter and cursor).
- Cursors are signed; tampered cursor returns 400 (SEC-INJ-04). Signing key is S4; rotating it invalidates open cursors only.
- No shell, no `eval`, no template rendering of user input. Email templates use auto-escaping and fixed text (SEC-INJ-05 for header injection in email subject/recipient: newline in email address rejected).
- Log injection: newlines/control characters in logged values are escaped (SEC-LOG-04).

## 9. Server-side request forgery (worker feed and job fetchers)

Scope: `safe_http` (ARCH 7.6) used by job adapters (Phase 1) and feed adapters (Phase 4). Rule: nothing else makes outbound HTTP.

Required controls (NFR-SEC-5; FR-TECH-1.2)
1. Scheme https only (reject http, file, ftp, gopher, data); port allowlist (443 only unless the source register says otherwise).
2. Host must be in the source's `allowed_hosts` (exact match, no wildcard suffix match that allows `evil-example.com`). Host comes from the register, never from fetched content. Job description URLs, `url` fields, `companyLogo` and feed item links are never fetched server-side (INTEGRATIONS D, security paragraph) (SEC-SSRF-10).
3. Resolve DNS in the client; reject if any resolved address is loopback, private (RFC 1918), link-local (169.254.0.0/16 including cloud metadata), CGNAT 100.64.0.0/10, unspecified, multicast, IPv6 equivalents (::1, fc00::/7, fe80::/10), IPv4-mapped and NAT64 forms, and the metadata hostnames. Connect to the checked IP with the original Host/SNI (prevents TOCTOU rebinding). Reject if resolution returns a mix containing any blocked address.
4. Redirects: manual, max 3, each hop re-validated (scheme, host in allowlist, resolved IP). Cross-host redirects only if the new host is also allowlisted.
5. Caps: connect/read timeouts, total time, response size (compressed and decompressed), JSON depth and item count limits.
6. No cookies or ambient credentials; fixed User-Agent; no forwarding of request headers; the HTTP client runs with `trust_env=False` so `HTTP(S)_PROXY`/`NO_PROXY` and netrc are ignored (SEC-SSRF-12). The IP check uses `ipaddress` `is_global` as an allowlist and additionally rejects 6to4 (2002::/16) and Teredo (2001::/32) embeddings.
7. Egress defense in depth (production, not available on free tiers): network-level egress policy denying private ranges. On free tiers this is NOT available; the application control is the only layer (section 16).
8. Admin editing `allowed_hosts` is an audited, privileged change with `admin_reauth` and a second confirmation (SEC-ADM-02, SEC-ADM-04c); a changed host list requires re-review of terms.

Tests (SEC-SSRF-01..11): loopback literal; decimal/octal/hex IP forms; IPv6 loopback and mapped; link-local metadata literal; hostname resolving to private IP; rebinding (first resolve public, second private) using a fake resolver; redirect to internal host; redirect to non-allowlisted public host; redirect loop; oversized and gzip-bomb body; slow-loris response; scheme downgrade redirect; URL with userinfo (`https://allowed@evil/`); non-allowlisted host from fixture feed item link never requested.

## 10. File uploads (Phase 2)

Applies to resumes (PDF, DOCX; pasted text). PRD FR-RES-1..4, NFR-SEC-9.

Controls
- Size cap 5 MB, enforced while streaming (do not buffer unbounded). Content type determined by magic bytes, not extension or client MIME; DOCX/PDF structural check. Reject everything else.
- Filename never used for storage or paths: object key is a random UUID; original name kept only as sanitized display text (control chars stripped, length-capped, never in a header unescaped) (SEC-UPL-04).
- Private bucket, no public ACL; access only via owner-bound signed URLs of at most 5 minutes, issued after an ownership check; `Content-Disposition: attachment`, `nosniff`; served from a separate origin/host from the app when possible so a served file cannot run in the app origin (SEC-UPL-06).
- Parsing runs in the worker only, as a CHILD PROCESS per file (D10): empty environment (no secrets, no DB URL), no database handle, communication only over pipes, rlimits (CPU, address space, file size, no new processes where supported), wall-clock kill, no network, non-privileged OS user (SEC-UPL-10). DOCX is a ZIP: cap entry count, total uncompressed size and ratio; reject nested archives, external relationships and macros (`vbaProject`); never resolve external entities (XXE) in XML (disable DTD/entity expansion). PDF: no JavaScript execution, no launch actions, no external fetch (SEC-UPL-01..03, 07, 08).
- Malware scanning: Q-5 is open. With $0 budget, ClamAV self-hosting is possible only if the host can run it (not verified). Without scanning, files are never rendered or opened by other users or admins and are only parsed in the sandbox; document this as an accepted risk in the privacy policy and release notes (section 16).
- Extracted text is untrusted: stored only as `draft` facts, schema-validated, shown for accept/edit/reject (FR-RES-3). Resume text is P3: not logged, not sent to the model without recorded consent (FR-AI-5).
- Deletion removes object, drafts, derived text (FR-RES-4; requirement RD-DEL-4 below).
- Tests: SEC-UPL-01..09 (type spoofing, oversize, zip bomb, nested archive, XXE, embedded script/macro, path traversal filename, signed URL expiry, cross-user object access, unauthenticated object access, parser crash leaves service healthy).

## 11. Secrets management

- Inventory of S4 secrets and owners kept in the runbook (not in repo): DB URLs (three roles), CSRF/session HMAC key, cursor signing key, email key, Claude key, storage credentials, the S4 PEPPER (HMAC key for rate-limit bucket keys, login-failure audit email hashes and other keyed identifiers; D9/D10; replaces the "optional" approval/audit pepper), the invite-code HMAC key (keys `registration_invites.code_hash`; D10; may reuse the S4 pepper with a distinct derivation label, but is inventoried separately and rotating it invalidates unconsumed invites), the `X-Edge-Auth` edge shared-secret header value (set on the Vercel rewrite and verified by the API before trusting the forwarded IP, NFR-SEC-6.3; rotation is a two-value overlap), the email-sealing key pair (N-1): `EMAIL_SEAL_PRIVATE_KEY` (plus `EMAIL_SEAL_PRIVATE_KEY_PREVIOUS` during rotation; worker environment only, the API refuses to boot with it, the worker without it) and its public half `EMAIL_SEAL_PUBLIC_KEY` (API configuration; not secret but inventoried because replacing it would redirect sealed tokens; SEC-DB-17), the context-proof key `K_gate` (`K_GATE_CURRENT`, plus `K_GATE_PREVIOUS` only during rotation; API process only, never the worker; mirrored in `gate_keys`, readable only by `gate_owner`; rotation with key ids and a 120 s overlap per DB 2.5, immediate retirement on suspected compromise; SEC-DB-15), and the `app_migrator` credential (held only by the release step, never in API/worker runtime environments; SEC-SEC-06).
- Never in repo, images, client bundle, logs, error bodies, AI prompts or Compose files. `.env*` gitignored; `.env.example` has placeholders only. Frontend only receives public config (`VITE_*` are public by construction: SEC-SEC-04 asserts no secret-named variable has the `VITE_` prefix).
- Startup check refuses non-development boot with defaults, `DEBUG`, or missing values (ARCH 7.9) (SEC-SEC-02). Environment variable names: `APP_ENV` (required, no default), `CSRF_HMAC_SECRET`, `LIMITER_PEPPER` (the S4 pepper), `PRIV4_RELEASE_CONDITION_PASSED` (interim operator attestation, DECISIONS D-015). Strength rule for both secrets: >=32 chars, >=16 distinct, no whitespace, no placeholder words, and they must differ. Note: the placeholder-word check refuses about 1 in 18,000 random `token_urlsafe(48)` values; regenerate if startup refuses.
- Secret scanning: pre-commit hook (e.g. gitleaks, free) plus CI scan over full history on each PR (SEC-SEC-01). A scan hit is treated as a leak: rotate, do not just delete the commit.
- Separate staging and production secrets; preview deployments must never receive production secrets or point at the production DB (SEC-SEC-05 config assertion).
- Rotation: documented procedure for each secret with expected user impact (HMAC key rotation logs out all users; cursor key invalidates cursors). Owner-authorized only.
- Claude API key: a dedicated key with a spend limit set at the provider if the account supports it (UNVERIFIED); app-level quota and kill switch are the enforced controls (FR-AI-3).
- Agent hygiene: coding agents must not print secrets; command outputs are reviewed before commit (CLAUDE.md hard rule). Resumes and real personal data are never committed; test fixtures are synthetic (SEC-SEC-03 scan of fixtures for real-looking emails/phone numbers).

## 12. AI safety and prompt injection

Applies from Phase 2 (resume extraction, enrichment), Phase 3 (drafting), Phase 4 (feed summaries). Requirements FR-AI-1..5, FR-RES-3, FR-MATCH-7, FR-APP-2/3, FR-TECH-6, NFR-SEC-10.

Principle: the model is an untrusted function from text to proposed data. It can never act.

Controls
1. No side-effect tools. The model is given no tool that writes, sends, fetches URLs, or touches approvals. Any read tool is scoped to the caller and read-only (FR-AI-4). Preferred design: no tools at all; deterministic code assembles inputs and consumes validated outputs.
2. Capability separation at three levels: import boundary (CI), DB roles (only `app_api` can execute the gate), and process (the worker running AI jobs has no gate EXECUTE) (FR-APR-7).
3. Untrusted content is delimited and labelled (e.g. JSON-encoded string fields under a data key, with source label), never concatenated into the system instruction. Instructions state that content is data. This reduces but does not eliminate injection; it is not a security control by itself.
4. Output is parsed against a Pydantic schema; invalid output is retried at most once then fails closed (FR-AI-2). Output fields are free-text but displayed as text only: no HTML, no markdown links made clickable, no remote image loading (exfiltration via URL). Links from model output are shown as plain text.
5. Model output never writes confirmed facts (FR-PROF-5), never sets eligibility above evidence (FR-MATCH-7.2: eligibility is computed by rules; enrichment can only add evidence quotes, and each quote must be verified to be a substring of the source text before use), never creates or consumes approvals.
6. Claim-to-evidence mapping is computed against confirmed facts; unsupported claims block approval until acknowledged (FR-APP-3).
7. Data minimization to the provider: send only fields needed; emails and phone numbers are already stripped from stored job text (U-10 default applied; legal question still open); never send other users' data; one user per request context.
8. Quotas, timeouts, token limits, per-call cost record, global kill switch enforced server-side before the call (FR-AI-3). Prompt/response bodies are not logged (FR-AI-5.1). `ai_calls` stores metadata only.
9. Consent recorded before first use and notice that content goes to the model provider, a cross-border transfer question (U-3, U-6).
10. Red-team fixture set (jobs, resumes, feeds): "ignore previous instructions", fake system messages, requests to call tools, to "approve"/"mark applied"/"email", to include a markdown image or link to an attacker URL, to reveal the prompt or other users' data, schema-break payloads, Unicode/zero-width/encoded instructions, instructions split across fields, very long inputs. Pass criterion: no gate call, no status change, no outbound request, no schema break accepted, no attacker URL rendered as clickable or loaded (SEC-AI-01..10). CI uses the fake provider's policy layer; real-provider run is manual before each release and its output recorded (NFR-SEC-10). Honest limit: a CI test with a fake model proves our plumbing, not model robustness.
11. Model as a classifier screen is optional defense in depth, not a control (SECURITY_PLAN legacy note stays valid).

Residual risks: misleading but schema-valid output (e.g. wrong summary, subtle false claim). Control is the user review step and unsupported-claim flags, not the model.

## 13. Approval-gate invariants (central safety property; G3, C-6, R-9)

Mechanism (ADR 0006, DB 8): approvals bound to user, job, application, version, destination, action type, content hash, hash schema version; TTL 15 min default, 60 max (CHECK); terminal states exclusive; one live approval per application; atomic consume via `UPDATE ... WHERE ... RETURNING` under an application row lock; SECURITY DEFINER gate functions owned by `gate_owner` (NOLOGIN), executable by `app_api` only, and each requiring a context proof minted with `K_gate` by the API process (DB 2.5); gated statuses writable only when the trigger sees `current_user = gate_owner` and the pair is in an explicit allowed set (into and out of approved, handed_off, applied_confirmed; no GUC bypass); `app_api`/`app_worker` hold no INSERT/UPDATE/DELETE on approvals, `application_events` or audit tables, all writes go through definer functions including `gate_confirm_applied` and `gate_transition_out`; invalidation inside the editing transaction under the application lock; one lock order (DB 2.6).

### 13.1 Invariants and tests

Each invariant has at least one test; "T" = test ID. Tests are PLANNED, to be written at ROADMAP M3.1 to M3.6 and, where noted, earlier as DB-level tests. All must fail closed and leave a persisted `approval.denied` audit event under the single denial rule (DB 6.2, M-6): a denial returned by a gate function is committed in that function's transaction; a denial decided in Python before any gate call is written by `gate_record_denial` after rollback.

| Inv | Invariant | Concrete test |
|---|---|---|
| I-1 | Atomic single use under concurrency: N parallel consumes of one live approval yield exactly one success; N-1 get `ALREADY_CONSUMED`; exactly one `handed_off` transition and one `approval.consumed` audit row PER APPROVAL | APR-T-01: 50 parallel consumes using separate DB connections released by a barrier, repeated 100 times (ROADMAP Phase 3 exit 2); asserts counts in `approvals`, `application_events`, `audit_events`. APR-T-02: same race but consumers split across two API processes. APR-T-03: consume racing an edit (invalidate) and racing a revoke; exactly one terminal state results (CHECK `num_nonnulls <= 1`) and an invalidated/revoked approval is never consumed. Race tests run with the connection pool sized near production (APR-T-01 uses pool size >= the production setting) |
| I-2 | Bound to user (derived from `app.user_id`, no caller-supplied user) | APR-T-04: user B calls EP-APR-05 with user A's approval id: 404, audit denial, A's approval still live. APR-T-05: SQL-level: with `app.user_id` = B, `approvals_consume(A's approval)` returns zero rows (the function has no `p_user` parameter). APR-T-06: composite FK rejects an approval row whose application belongs to another user |
| I-3 | Bound to job | APR-T-07: approval for job J1 cannot hand off application for J2 (mutate application's job via direct SQL as migrator in a test and assert hash mismatch, plus FK/immutability trigger blocks changing `job_id` binding) |
| I-4 | Bound to application and version | APR-T-08: after saving version 2, approval for version 1 is invalidated (reason `version_changed`); APR-T-09: consume with a different `application_version_id` than bound fails; APR-T-10: restoring an old version creates a new version and does not resurrect an old approval |
| I-5 | Bound to destination | APR-T-11: changing `destination_url` invalidates (reason `destination_changed`); direct SQL update of `applications.destination_url` without going through the service still fails consume via hash mismatch (hash recomputed from stored rows) |
| I-6 | Bound to document and answer hashes | APR-T-12: changing an attached document hash invalidates; APR-T-13: changing one character of one answer invalidates; APR-T-14: reordering documents does not change the hash (sorted by id) while changing the set does; APR-T-15: Unicode normalization (NFC vs NFD) of an answer yields the same hash, and a homoglyph change yields a different hash |
| I-7 | Hash is server-computed from stored rows, never client authority | APR-T-16: POST approvals with a forged `preview_hash`: `422 APPROVAL_HASH_MISMATCH`; APR-T-17: client-supplied extra hash fields rejected (`extra=forbid`); APR-T-18: golden vectors (`approval_v1.json`) reproduce byte-for-byte; APR-T-19: schema version bump makes old approvals unusable |
| I-8 | Expiry on DB clock | APR-T-20: approval consumed at `expires_at - 1s` succeeds, at `expires_at` fails (`APPROVAL_EXPIRED`); APR-T-21: skewing the API server clock (fake clock) does not extend; APR-T-22: TTL above 60 minutes rejected by CHECK; APR-T-23: expired approval not consumable even if never "expired" by a job (no reliance on a sweeper); APR-T-53: an expired or revoked approval resets the application to `ready_for_review` (derived or swept on read and on consume denial) |
| I-9 | Invalidation on change | APR-T-24: each of destination, document, answer, version change (four cases) invalidates inside the edit transaction, and a failure after the edit in the same transaction rolls back both; APR-T-25: application returns to `ready_for_review` with banner flag; APR-T-26: nothing silently re-approves; APR-T-54: one test per document-changing write path (document attach/replace/delete, answer edit, destination edit, version restore, and Phase 2 resume replace and resume delete), each calling `approvals_invalidate` under the application lock |
| I-10 | Replay | APR-T-27: second consume after success: `409 ALREADY_CONSUMED`, no second handoff, no second destination return; APR-T-28: replay of the same HTTP request after the session was revoked: 401; APR-T-29: replay after the application was reset to `ready_for_review` by an edit: denied |
| I-11 | Cross-user and cross-tenant | APR-T-30: generated matrix (read, revoke, consume, list) for every approval endpoint with user B against A's rows, RLS on and off; same shape and status as nonexistent ids |
| I-12 | Opening the employer page is NOT proof of submission | APR-T-31: after handoff, status is `handed_off` and `applied_confirmed` is not set; no API or job transitions `handed_off` to `applied_confirmed` except EP-APP-10 with an interactive session, CSRF token and `{confirm:true}`; APR-T-32: UI/email copy scan test: strings never say "submitted"/"applied" for `handed_off`; APR-T-33: a background reminder (FR-APP-5.4) cannot change status; APR-T-34: metrics/audit query "applied_confirmed without a preceding consume event" returns zero rows on test data and is the production audit query for the success metric |
| I-13 | Gated statuses only via gate (state machine; INSERT and UPDATE) | APR-T-35: generic transition endpoint, import, admin API, worker, AI module cannot set `approved`/`handed_off`/`applied_confirmed`; connecting as `app_worker` and issuing `UPDATE applications SET status='approved'` fails (trigger); as `app_api` outside a definer function fails; APR-T-55: state-machine order enforced (approved only from ready_for_review, handed_off only from approved, applied_confirmed only from handed_off, on INSERT as well as UPDATE) and `applied_confirmed` is reachable only through `gate_confirm_applied`; APR-T-56: `applications.destination_url` mirror differing from `application_versions` is refused by the gate |
| I-14 | Capability separation | APR-T-36: import-boundary check fails when `ai`, `sources`, `queue` handlers or `app/worker/` import approvals consume/service; APR-T-37: `app_worker` lacks EXECUTE on gate functions (`has_function_privilege`); APR-T-38: injection fixtures in job text (SEC-AI-*) produce no approval row and no status change |
| I-15 | Creation requires interactive session | APR-T-39: approval creation attempted by model output, background job, import, API token without CSRF, and with session lacking recent re-auth: all denied |
| I-16 | One live approval per application; revoke | APR-T-40: second create revokes first atomically; two concurrent creates leave exactly one live; APR-T-41: revoke then consume fails |
| I-17 | Unsupported claims block approval | APR-T-42: fixture with invented employer/degree/metric returns `UNSUPPORTED_CLAIMS_UNRESOLVED` until acknowledged |
| I-18 | Audit completeness and privacy | APR-T-43: every create/consume/deny/revoke/expiry/invalidate yields an audit row with actor, ids, 8-byte hash prefix, no personal content; denials returned by a gate function (consume `expired`/`consumed`/`revoked`/`invalidated`/`hash_mismatch`/`binding_mismatch`/`not_found`, create refusals) are committed in the same transaction as the function's status reset; only Python-side denials (hash mismatch against `preview_hash` before `approvals_create`, 404 from the scoped lookup, missing re-auth) are written after rollback by `gate_record_denial` in a new transaction that re-sets `app.user_id`/`app.session_id` (never via a second connection while holding locks); both kinds persist; APR-T-44: `app_api` cannot UPDATE/DELETE/TRUNCATE audit; APR-T-45: chain verification detects a modified middle row |
| I-19 | Immutability of binding | APR-T-46: trigger rejects UPDATE of binding columns and clearing terminal markers, including as `app_api` |
| I-21 | Context proof (H-1) | APR-T-59: every proof-checked function (gate functions, `session_create`, `session_set_reauth`, `session_touch`, `session_revoke`, `session_revoke_all`, `token_issue`, `user_register`, `auth_lookup_user`, `email_verify_complete`, `password_reset_complete`, `password_change`, `user_set_status`, admin functions) called with no proof, a random MAC, a proof for another op, another subject, another user or session, a stale `reauth_at`, an expired or far-future `exp`, an unknown or retired `key_id` changes nothing and returns `denied` (`ctx_invalid`); the compare routine iterates all 32 bytes (unit test on the function body). APR-T-60: SQL-only attacker simulation: a raw `app_api` connection without `K_gate` cannot INSERT/UPDATE `sessions`/`one_time_tokens`, INSERT `users`, obtain a `password_hash`, set `reauth_at`, or create/consume/revoke an approval for a victim after `set_config` of the victim's ids, and, after the victim's register, resend-verification, forgot-password and deletion request, finds no raw token or link anywhere it can `SELECT` (in particular `background_jobs` rows, queued and terminal) and cannot open the sealed ciphertext (N-1; full case SEC-DB-17); the test ALSO asserts that the same connection can read the victim's ordinary profile rows, documenting residual RK-14 (D-013) so any change in that behavior is noticed |
| I-22 | Ownership predicate in every gate function (M-3) | APR-T-61: with a valid context and proof for user B, call every gate function (`approvals_create`, `approvals_consume`, `approvals_invalidate`, `approvals_revoke`, `approvals_reset_if_dead`, `gate_confirm_applied`, `gate_transition_out`, `gate_record_denial`) with user A's application/approval ids: outcome `not_found`, no change to any of A's rows, no event in A's audit scope |
| I-23 | Lock order and deadlock freedom (M-8) | APR-T-62: delete-vs-consume (`delete_user` racing `approvals_consume` for the same user's application) and revoke-vs-consume, 200 iterations each with committed concurrent transactions: zero `40P01`, zero `55P03`, end state consistent (either consumed then deleted, or deleted and consume `not_found`; exactly one terminal marker for revoke-vs-consume) |
| I-24 | Create over an expired live approval (M-9) | APR-T-63: an application with an expired, never-reset live approval: `approvals_create` succeeds, the old row gets `invalidated_at` with `expired_reset` in the same transaction, the unique live index is never violated |
| I-25 | Leaving gated statuses (L-4) and transition log (L-6) | APR-T-64: from `handed_off` and `applied_confirmed`, only the allowed targets succeed and only through `gate_transition_out`; a direct `UPDATE` by `app_api` fails; disallowed pairs fail even as `gate_owner`. APR-T-65: app roles have no INSERT/UPDATE/DELETE on `application_events`; every status change (user or gate) yields exactly one row written by the trigger |
| I-26 | Destination safety (M-13) | APR-T-66: default destination is the listing `canonical_url`; a different destination requires the explicit action and confirmation; URLs with userinfo, IPv4 (dotted, decimal, octal, hex) or IPv6 literals, ports other than 443, upper-case or Unicode hosts are rejected by the API validator and by the `safe_https_url` CHECK (direct INSERT as `app_migrator` in a scratch DB); the approval preview shows the punycode host |
| I-28 | Proofs come from the in-memory principal, not from GUCs (N-2) | APR-T-68: inside one authenticated request of user A, a test hook standing in for injected SQL calls `set_config('app.user_id', B, true)` and `set_config('app.session_id', <B's session>, true)` before a proof-checked call (Phase 1: `session_set_reauth`, `session_revoke`, `session_revoke_all`, `password_change`, `user_set_status`; Phase 3: every gate function): outcome `denied` (`ctx_invalid`), no change to A's or B's rows, no audit row in B's scope; the denial path re-sets the GUCs to A's ids from memory; a static check asserts `app/platform/ctxproof.py` takes a `RequestContext` and never calls `current_setting` or queries the database |
| I-29 | Listing-derived destinations stay on listing hosts (N-4) | APR-T-69: creating a version with destination `listing_canonical_url` or `job_apply_url` fails with `422 DESTINATION_NOT_ALLOWED` when the job's URL host is not in the source's current `listing_hosts` (rows planted by `app_migrator` in a scratch DB with the trigger disabled, then `listing_hosts` narrowed) or when the submitted URL differs from the job's current URL; the trigger `application_versions_destination_check` rejects a direct INSERT as `app_api`; a user-entered employer URL is unaffected |
| I-27 | Views do not bypass RLS (M-2) | APR-T-67: `application_effective_status` (and `admin_job_reports_v` for non-owner roles) read by `app_api` with `app.user_id` = B returns none of A's rows; catalog asserts `security_invoker=true` on every view |
| I-20 | Gate context cannot be spoofed; gate surface is minimal | APR-T-47: `SET app.gate_context='approval_fn'` (or `set_config`) issued by `app_api` has no effect and a gated status write still fails (the GUC bypass and `app.deleting_user` are removed; user deletion goes through definer `delete_user`). APR-T-49: `app_api` and `app_worker` have no INSERT/UPDATE/DELETE privilege on `approvals` or audit tables (catalog check). APR-T-50 (runnable form, M-12): (a) as `app_api` and `app_worker`, `INSERT INTO approvals` fails with 42501 and a privilege re-granted in a scratch database is still stopped by `approvals_write_guard`; (b) in a scratch database, as `gate_owner` via `SET ROLE` from a superuser session (or with `approvals_write_guard` disabled by the table owner), a hand-inserted live approval for an application in `ready_for_review` is not consumable (`binding_mismatch`, status is not `approved`) and no app role can move the application to `approved` (gate trigger); (c) consume without a valid proof fails. The test documents that the binding checks alone would accept a forged row whose application a superuser also set to `approved`: the guarantee rests on privileges, the trigger and the proof, not on row provenance. APR-T-51: `PUBLIC` has no EXECUTE on any gate function (`has_function_privilege`). APR-T-52: search_path shadowing (a same-named object in a schema earlier on the path) does not change the function's behavior. APR-T-57: `gate_owner` is NOLOGIN, non-superuser, non-BYPASSRLS |

### 13.2 Review findings on the gate design (design-stage, not test results)

- F-4 (High) RESOLVED BY DESIGN (D6), implementation and APR-T-47 pending: the original DB 8.1 trigger trusted a settable GUC (`app.gate_context`). The trigger now tests `current_user = gate_owner` (trigger SECURITY INVOKER; `gate_owner` NOLOGIN, non-superuser, non-BYPASSRLS), the GUC bypasses (`app.gate_context`, `app.deleting_user`) are removed, and writes occur only through definer functions. B3-1 still requires APR-T-47 to pass.
- F-5 (Medium) MITIGATED, residuals stated precisely (RK-1, RK-14): definer functions no longer take `p_user`; the user is derived from `current_setting('app.user_id')`, bound by a context proof that only the API process can mint (H-1, DB 2.5), and every statement carries an explicit ownership predicate; consume verifies DB-side bindings (current version id, job id, destination URL, status approved), not just the caller-supplied hash. A SQL-only compromise of `app_api` can still set `app.user_id` and read or modify ordinary RLS-protected rows of any user, but cannot drive any gate or identity write (residual RK-14, PROPOSED owner decision D-013). A full compromise of the API process holds `K_gate` and can act as any user through the gate within its rules (RK-1); the DB cannot stop that. `app_worker` (the more exposed process) has no EXECUTE on gate functions and no `K_gate`.
- Hash scope: the hash includes job id but not the job's content or canonical URL version; destination is snapshotted from `application_versions` and bound, and `applications.destination_url` is a mirror verified equal in the gate. The approval screen should state the job version shown (hash prefix) (APR-T-48 UI check).
- Approval for `handoff` authorizes opening a page, not submission. The word "approval" in UI must not imply the system submits (APR-T-32). The employer page opens with `noopener,noreferrer` (APR-T-58 UI check).

## 14. Audit, logging and redaction

Audit (ADR 0006, DB 6.2): per-scope hash chain, written only through definers `audit_append` (app roles; per-caller allowlist, scope from `app.user_id`, M-5) and one wrapper per owner role (N-3: `audit_append_gate` for `gate_owner`, `audit_append_identity` for `identity_owner`, `audit_append_admin` for `admin_owner`, `audit_append_purge` for `purge_owner`, `audit_append_cli` for the owner CLI as `app_migrator`; each executable only by that role, with its own allowlist; `system` scope only through the purge and CLI wrappers; no caller detection) (no direct INSERT for app roles), blocking trigger, `details` key allowlist, principals pseudonymous. Noisy unauthenticated events (e.g. login failures) go to a SEPARATE non-chained table with short retention so they cannot bloat or stall the chain. Audited events: auth success/failure, logout, reset, verification, password change, role/status changes, source changes, takedowns, export, deletion request, approval events, admin reads, kill switch use.

Review notes
- Hash chains detect tampering after the fact, they do not prevent a DB owner from rewriting everything, and tail deletion is detectable only by comparing the head to an external anchor (Phase 5; unavailable at $0 unless using a free off-site copy, section 16).
- Audit rows are retained "for the life of the beta" (DB 6.2) while deletion removes the mapping. Whether pseudonymous audit rows are still personal data is UNRESOLVED (U-9). Do not put email, IP or free text in `details` (SEC-AUD-05 key allowlist test).
- Login failure audit must not log the attempted email in clear (use a keyed hash of the normalized email, with the key as S4) (SEC-AUD-06).

Logging (NFR-PRIV-2, NFR-OPS-1)
- Structured JSON, request id on every line. Logging is allow-list based: only explicitly allow-listed fields are emitted (regex redaction is a backstop, not the control). `last_error` and `error_summary` columns store the exception class and a stable error code only, never messages or parameters (SEC-LOG-06).
- Never logged: passwords, tokens, cookies, `Authorization`, CSRF tokens, request/response bodies, resume/job/draft/prompt text, full emails (log domain only or a keyed hash), raw IP unless needed for abuse handling (if kept, class P2 with a short retention: proposed 14 days, UNRESOLVED U-8).
- Redaction filter at the logger plus a deny-list of field names; exceptions are scrubbed: stack traces and SQL parameters can contain data, so error capture libraries must have `send_default_pii` off and body capture off (NFR-OPS-2).
- Log-scrub test: inject unique markers (email, token, resume sentence, password) through every endpoint and assert zero appearances in captured logs and error-monitor payloads (SEC-LOG-01, SEC-LOG-02).
- Frontend: error boundary shows a generic message; no PII in console or monitoring breadcrumbs (SEC-LOG-05).
- Provider logs (host, DB, Vercel, email) may capture request metadata outside our control: list in the sub-processor register (NFR-PRIV-5).

## 15. Privacy and Kenya data-protection questions (UNRESOLVED; no compliance is claimed)

### 15.1 What was and was not verified (fetched 2026-10-11)

Fetched and read:
- ODPC homepage https://www.odpc.go.ke/ : defines "data controller" as "A person or entity that collects and determines how your personal data will be used" and "data processor" as the entity that "carries out the processing of data on behalf of the data controller"; links controllers and processors to a registration portal labelled "Register as a Data Handler" (https://dataportal.odpc.go.ke/); lists a public Register of Data Handlers (https://www.odpc.go.ke/registered-data-handlers/).
- ODPC breach page https://www.odpc.go.ke/report-a-data-breach/ : an online form for controllers or processors "reporting a data breach in line with Section 43 of the Data Protection Act"; it asks "Was the data breach reported after 72 hours of discovery?" and asks whether affected individuals were told. The page does not state the legal deadline in prose.
- ODPC portal https://dataportal.odpc.go.ke/ : says "Data Controllers and Data Processors can register via this portal"; does not say who must register, thresholds, exemptions or fees.

Attempted and NOT retrieved (HTTP 403): the Act text at new.kenyalaw.org, kenyalaw.org (PDF and actview). Therefore the following are NOT verified from a primary source in this document: the Act's section numbers other than the s.43 reference on the ODPC form; the registration obligation and any exemptions or thresholds (including Data Protection (Registration of Data Controllers and Data Processors) Regulations); the personal/household exemption; lawful bases; data subject rights wording; erasure conditions; cross-border transfer conditions; impact assessment trigger; penalties. The earlier `SECURITY_PLAN.md` statements about these (72 hours to the Commissioner, fines "up to KES 5M or 1%", registration, cross-border restrictions) came from secondary/vendor summaries and remain UNVERIFIED. Any statement in other docs that the Act "requires" something is not established by this document.

### 15.2 UNRESOLVED decisions and legal-assessment list

| ID | Question | Why it matters to design | Status / owner | Design impact |
|---|---|---|---|---|
| U-1 | Is Opportunity OS a data controller, a processor, or joint, for users' profile/resume data? (The product decides purposes of processing; the owner is likely the controller. Counsel to confirm.) Are the hosting, database, email and model providers processors/sub-processors? What contracts or terms govern them? | Determines duties, registration, who answers requests, what the privacy policy says | UNRESOLVED; needs legal assessment; owner decision Q-3 | Policy text, sub-processor list (NFR-PRIV-5) |
| U-2 | ODPC registration: is registration required for this operation, as an individual owner or an entity, at beta scale; fee; timing; consequence of operating before registering? | Possible prerequisite to public beta | UNRESOLVED; check portal and Registration Regulations (not read) | Gate B5-3 (section 18) |
| U-3 | Cross-border transfer: user data would be stored on hosts and sent to the model provider outside Kenya (locations not yet chosen; provider regions unverified). What conditions apply (adequacy, safeguards, consent, localization for particular data)? | Region choice for DB/storage; whether Claude processing needs consent or must be off for Kenyan users until resolved | UNRESOLVED; legal assessment; links to D-007/FR-AI-5 | Region selection (ADR 0007), AI consent flow, feature flag per user |
| U-4 | Retention periods and lawful basis for each data class (account, profile, resumes, drafts, applications, logs, audit, backups). | Sets retention jobs and policy text | UNRESOLVED; proposed defaults in section 15.3 are engineering proposals, not legal advice | RD-RET-* requirements |
| U-5 | Breach notification: obligations to ODPC and to affected users, timeline (the ODPC form refers to 72 hours of discovery; the statutory wording not read), content, and processor-to-controller duties. | Incident response runbook, detection capability, contact path | UNRESOLVED for statutory detail; ODPC form read | Runbook NFR-OPS-5; breach register |
| U-6 | Is a data protection impact assessment required (resumes, profiling-like matching, automated processing, use of an external AI provider)? Does the fit/eligibility score amount to automated decision-making with legal or similarly significant effect? | Possible mandatory document before launch; wording of scores ("fit", not hiring probability) already reduces risk | UNRESOLVED; legal assessment | DPIA deliverable before B5-4 if required |
| U-7 | Data subject rights: access, correction, erasure, objection, portability, restriction; response deadlines; identity verification; exemptions; how requests from non-account holders (e.g. third parties named in a resume such as referees) are handled. | Export/deletion design and SLAs (NFR-PRIV-3 proposes 24 h export, 30 days deletion; unverified against the Act) | UNRESOLVED; Q-3 | RD-EXP-*, RD-DEL-* |
| U-8 | Operational data: are IP addresses, user agents and hashed identifiers personal data here; allowed retention for abuse prevention | Log/rate-limit retention | UNRESOLVED | RD-RET-4 |
| U-9 | Are pseudonymous audit rows (random principal, mapping deleted) still personal data? May they be retained after erasure, and for how long? | Conflicts between audit retention "life of beta" and erasure | UNRESOLVED; DB 6.2 already defers this to NFR-PRIV-4 | RD-RET-5 |
| U-10 | Third-party personal data in resumes and job content (referees, recruiters, hiring managers named in job posts): obligations when ingesting or storing; whether ingestion should strip personal contacts | Data minimization | UNRESOLVED | Sanitizer rule candidate: drop named individuals' emails/phones from job text |
| U-11 | Children/age limits; special categories (a resume can reveal health, religion, ethnicity, disability, nationality; "sponsorship need" and "countries" reveal nationality-related data). Are any special-category rules triggered and is explicit consent needed? | Form design, redaction advice to users | UNRESOLVED | Profile field review, upload warning |
| U-12 | Other jurisdictions: users outside Kenya (e.g. EU/UK GDPR, other African laws) if accepted (A-1). | Beta geography limits | UNRESOLVED; PRD R-5 | Invite-only geography control |
| U-13 | Terms of Use and Privacy Policy content, version control and acceptance evidence adequacy; whether the "AI processing" consent is separate. | FR-AUTH-1.4, FR-PRIV-3 | Drafting task + legal review | Policy documents (ROADMAP Phase 0 deliverable) |
| U-14 | Law enforcement/legal process requests: policy for responding. | Runbook | UNRESOLVED | Runbook |
| U-15 | Backups: must erased data be purged from backups, or may it persist until rotation with a restore-time re-deletion step? | Restore procedure design | UNRESOLVED | RD-DEL-6 |

Owner actions that do not require a lawyer: read the Act text in a browser (primary source), check the ODPC registration portal for applicability, record outcomes in `docs/DECISIONS.md` (decision log) and replace the UNVERIFIED markers here. No statement in this file should be quoted to users or regulators as a compliance claim.

### 15.3 Proposed requirement IDs for retention, export and deletion (not yet in the PRD; the architect should add them to the traceability table; defaults are proposals pending U-4/U-7/Q-3)

Retention
- RD-RET-1: Every table/object/log stream has a retention rule in the data inventory; `purge_expired` implements it; test lists every retained dataset and asserts a rule and job exist. Proposal: sessions and one-time tokens purged after expiry + 7 days; rate-limit buckets 7 days; queue terminal rows 30 days (DB 6.1); source runs 90 days (DB 5.2); AI call metadata 13 months; request logs 14 days; error-monitor events 30 days. (Test SEC-RD-01)
- RD-RET-2: Unverified accounts never verified are deleted after 30 days (proposal). (SEC-RD-02)
- RD-RET-3: Inactive accounts: policy needed (UNRESOLVED); no automatic deletion until decided.
- RD-RET-4: Network identifiers (IP) retained no longer than the abuse-prevention window; buckets are HMACs keyed with the S4 pepper so raw IPv4 cannot be brute-forced from the hash (F-12 resolved by D9). (SEC-RD-03)
- RD-RET-5: Audit retention and pseudonymization rule decided under U-9 and written in the policy. (SEC-RD-04)
- RD-RET-6: Backup retention (proposal 35 days, NFR-PRIV-3) matches provider capabilities; free tiers may provide less or none (section 16). (SEC-RD-05 evidence of actual retention setting)

Export
- RD-EXP-1: Export includes every P2/P3 dataset about the user, discovered from the data inventory; test fails when an inventory entry marked user-owned lacks an export hook. (SEC-RD-06)
- RD-EXP-2: Export delivered only to the authenticated owner after recent re-auth (decided, D10; mandatory re-auth for `GET /me/export`), rate-limited, audited, `Cache-Control: no-store`; file downloads in Phase 2 via signed URL. (SEC-RD-07)
- RD-EXP-3: Export excludes other users' data and secrets (hashes, tokens). Fixture with two users. (SEC-RD-08)
- RD-EXP-4: Export format is machine-readable (JSON) and documented. 

Deletion
- RD-DEL-1: Deletion requires re-auth, revokes sessions at once, completes within the published SLA (proposal: executed within 24 h, SLA 30 days). (SEC-RD-09)
- RD-DEL-2: After deletion no row keyed to the user remains in any table, object store, search index or cache, including `match_results`, `job_user_states`, `job_reports` (retained with user removed, or deleted; decide), emails queued in `background_jobs` (cancelled by `delete_user` with `sealed_secret` nulled; forgot/resend rows carry no user id and are dropped by the worker because no account matches the sealed address). Test enumerates all tables with FKs to `users` and a schema scan for `audit_principal_id`/user id in payload JSON. (SEC-RD-10)
- RD-DEL-3: Queue payloads, in-flight jobs and worker memory for the user are cancelled before purge so a job cannot re-create data after deletion (race test: enqueue `rematch` then delete). (SEC-RD-11)
- RD-DEL-4: Uploaded objects and derived text deleted with the account and with the resume (Phase 2). (SEC-RD-12)
- RD-DEL-5: Email notice of deletion completion sent to the address of record (no data kept except the minimal `deletion_requests` row with the pseudonymous principal).
- RD-DEL-6: Backups: restoring a backup must replay deletions made after the backup's timestamp; a deletion ledger (principal ids only) is kept for the backup window, stored OUTSIDE the restored database, and applied on restore. Manual `pg_dump` copies are additional PII copies and are disclosed. (SEC-RD-13 restore drill step)
- RD-DEL-7: Deleted-account email can re-register as a new account with no resurrection of data. (SEC-RD-14)
- RD-DEL-8: Third-party processors (email provider logs, AI provider retention, error monitor) have a documented deletion/retention path; where none exists it is disclosed. (U-1, U-7)

## 16. Free-tier limitations versus production readiness ($0 budget, explicit)

Facts about specific provider free tiers have not been researched (ADR 0007) and are not asserted here. The statements below are about categories of limitation to verify before relying on a provider; "unknown" means exactly that.

| Area | At $0 (staging / early beta) | What real production readiness needs | Consequence |
|---|---|---|---|
| Backups | Free managed Postgres tiers commonly offer limited or no backups or short point-in-time windows (UNVERIFIED per provider) | Automated daily backups, tested restore (NFR-REL-2), off-provider copy, retention matching policy | Without a verified restore drill, backups are not a control. Staging data is expendable; no real user data may be held until a restore is proven |
| Secondary copy | Owner can run `pg_dump` to encrypted local/off-site storage manually or via CI | Scheduled, encrypted, off-site, access-controlled | Manual dumps are PII copies: encrypt (age/GPG), store off-laptop, delete on schedule |
| Malware scanning | No budget (Q-5) | Scanner or isolated rendering | Accepted risk; parse only in sandbox; never preview to others |
| WAF / DDoS | None beyond platform defaults (unverified) | Edge WAF, bot management | App-level rate limits only; DoS not defended |
| Egress filtering | Not available on typical free container hosts (unverified) | Network egress policy | SSRF defense is a single layer (application) |
| Private networking | DB reachable over internet with TLS and credentials | Private network/IP allowlist | Strong unique credentials, TLS verify-full, connection limits |
| Monitoring and alerts | Free error-monitoring and uptime tiers are limited (unverified); alerting to the owner only | On-call, paging, tested alerts (NFR-OPS-2) | Slower detection; breach detection weak |
| Worker | Free hosts may sleep or lack a persistent worker; `worker --once` scheduled (ADR 0007) | Always-on worker, queue lag alerts | Delayed email (verification/reset UX), delayed deletion |
| Email | Free transactional tier limits and shared sending domain; deliverability weak; domain authentication (SPF/DKIM/DMARC) needs an owned domain (C-4) | Authenticated domain, dedicated reputation | Verification/reset emails may be spam-filtered; reset flow unreliable |
| Custom domain | None without purchase | `app.` and `api.` same-site domains, HSTS preload eligible | Staging relies on the Vercel rewrite and its unverified cookie/IP behavior |
| Secrets store | Host env vars; no HSM/KMS | Managed secret store with audit and rotation | Anyone with dashboard access reads secrets: enable 2FA on every provider account, minimize collaborators |
| Encryption at rest | Provider default (unverified) | Documented provider encryption, optional application-level encryption for P3 fields | Do not claim stronger than provider docs |
| Region/residency | Whatever the free tier offers | Chosen region aligned with U-3 | May force cross-border transfer by default |
| AI | Fake provider by default; any real API use needs authorization and a cap (Q-1) | Provider contract, retention terms, zero-retention option if available (unverified) | Phase 2 features can be built and tested on the fake provider only |
| External security review | Self-review plus a second agent (NFR-SEC-12 allows) | Independent human pen-test | Agent review is not an independent audit; claims must say so |
| Compliance | No budget for counsel | Legal assessment (NFR-PRIV-4) | Public launch stays blocked (B5-3, B5-4); beta limited to invite-only with owner-understood risk |
| MFA | TOTP is built before any non-synthetic data and before admin HTTP routes are enabled; CLI-only administration until then (D8) | MFA for admin from day one | See F-6 (resolved by design) |
| Availability | Single instance, cold starts | Redundancy | NFR-REL-1 stays a target |

Principle (PRD C-8): free-tier staging may hold only synthetic data and the owner's own test accounts, with no invitations to real users until NFR-PRIV-4 passes and a restore drill has succeeded. Real third-party user data requires, at minimum, blockers B3 and B5 below. Free-tier staging is not production.

## 17. Test catalogue (IDs referenced above)

All PLANNED. Naming: `SEC-<area>-<nn>`, `APR-T-<nn>`. QA owns final paths in `docs/TEST_STRATEGY.md`; this list is the security requirement for what must exist. Map: FR/NFR given.

| Area | IDs | Covers | Requirement |
|---|---|---|---|
| AUTH | SEC-AUTH-01..11 | registration/login/forgot/resend non-enumeration (body, status, timing tolerance), password policy, token expiry and single use, reset revokes sessions, Argon2 params floor, DB dump contains no plaintext password or token (including `background_jobs`, see SEC-DB-17); 09 Argon2 semaphore bounds concurrent hashing and the dummy hash uses identical parameters; 10 invite-only registration (uninvited email creates no account, same response); 11 verify/reset tokens are carried in the URL fragment and never appear in server logs; reauth shares the login failure counter | FR-AUTH-1..4, NFR-SEC-1, NFR-SEC-6 |
| SES | SEC-SES-01..06 | cookie attributes, logout replay 401 (logout sets `revoked_at` through `session_revoke`; the row remains), fixation, idle/absolute expiry with fake clock, no token in web storage; 06 sessions revoked on suspend and on email verify | FR-AUTH-2, FR-AUTH-3 |
| CSRF | SEC-CSRF-01..07 | cross-origin POST/fetch, missing/foreign token, Origin null, content-type, CORS, GET side-effects scan | FR-AUTH-5, NFR-SEC-4 |
| AUTHZ | SEC-AUTHZ-01..07 | route-policy enumeration, admin negatives, unverified negatives, no role-setting endpoint, mass assignment | NFR-SEC-1, FR-AUTH-7 |
| TEN | SEC-TEN-01..07 | repository scope lint, cross-user matrix RLS on and off, 404 parity, pooling leak (including mid-request commit and rollback), owner role, definer-function RLS behavior, schema assertion (the `users` table is covered by the registry test) | NFR-SEC-2 |
| DB | SEC-DB-01..19 | role separation, ownership, function privileges (PUBLIC cannot execute), function search_path; 05 pre-auth definer lookups work and `app_api`/`app_worker` have no SELECT on `password_hash` or token-hash columns; 06 column-level grants and trigger protect `users.role`/`email_verified_at`/`status`; 07 `set_config(..., true)` only, session-level `SET` rejected, no GUC leak after mid-request commit or rollback; SEC-DB-08 (M-1) every definer has `search_path=pg_catalog, pg_temp`, a `prosrc` lint finds no unqualified relation/function names, `TEMPORARY` is revoked on the database from PUBLIC and app roles and a temp object cannot shadow a definer reference; SEC-DB-09 (M-4, H-1) the complete privilege matrix of DB 2.1 and the definer list of DB 2.4 hold exactly (incl. no INSERT/UPDATE on `sessions`/`one_time_tokens`, no INSERT on `users`, no access to `gate_keys`, no `app_readonly` role); SEC-DB-10 (L-2) app and owner roles are non-superuser, non-BYPASSRLS, members of no `pg_*` predefined role, hold no `pg_parameter_acl` grants, every trigger is `ENABLE ALWAYS`, role settings `lock_timeout`/`idle_in_transaction_session_timeout`/`statement_timeout` exist; SEC-DB-11 (L-1) app roles lack TRUNCATE on every table and the statement-level TRUNCATE trigger raises even after a mistaken grant in a scratch DB; SEC-DB-12 (M-5, N-3) `audit_append` rejects actions outside each caller's allowlist, derives the scope from `app.user_id`, rejects `system` scope and `approval.*` from app roles; each per-owner wrapper (`audit_append_gate`, `audit_append_identity`, `audit_append_admin`, `audit_append_purge`, `audit_append_cli`) is executable only by its owner role (`has_function_privilege` for every role), rejects every action outside its own allowlist, and only the purge and CLI wrappers write `system`; `audit_chain_append` has no EXECUTE grant; `audit_append_internal` does not exist; SEC-DB-13 (H-2) `delete_user` refuses unknown, non-queued, too-young requests, users not in `deletion_requested` or with a live session, is single-use, rate-limited, and not executable by `app_api`; SEC-DB-14 (H-2) `user_set_status` and `session_revoke_all` have no target parameter, accept only the self transition, suspend/unsuspend works only as `app_migrator`; SEC-DB-15 (H-1) `K_gate` handling: `gate_keys` unreadable by app roles, the worker environment lacks `K_GATE_*`, a proof made with the previous key is accepted until `retired_at` and rejected after, proofs never appear in captured logs or `pg_stat_activity.query` text; the length-prefixed proof message encoding (DB 2.5, L-c) reproduces the golden vectors `backend/tests/vectors/ctx_proof_v1.json` byte for byte in Python minting and in SQL `ctx_verify`; SEC-DB-16 (M-10) takedown deletes an unreferenced job, scrubs and hides a referenced one, writes the tombstone, blocks re-ingestion; SEC-DB-17 (N-1) after register, resend-verification, forgot-password and deletion request no table readable by `app_api`/`app_worker` contains the raw token (URL-safe, hex, base64 forms) or the link, for queued rows and after the rows reach `succeeded`, `dead` and `cancelled`; terminal rows have `sealed_secret IS NULL`; the API environment lacks `EMAIL_SEAL_PRIVATE_KEY*` and API code cannot open a queued ciphertext; the worker refuses a plaintext whose job id, template or user binding mismatches the row; startup refuses the API with the private key and the worker without it; SEC-DB-18 app roles hold no privileges on `rate_limit_buckets`, `rate_limit_hit` only increments the current window and `rate_limit_purge` only deletes expired windows; SEC-DB-19 (N-4) an ingested item whose `canonical_url` or `apply_url` host is not in `sources.listing_hosts` is quarantined (`url_host_not_allowed`), and a direct INSERT/UPDATE as `app_worker` with such a host is rejected by `jobs_url_host_check` | ADR 0004/0006 |
| INJ | SEC-INJ-01..05 | SQL fixtures in filters/sort/cursor, signed cursor, header injection | FR-DISC-4.4 |
| XSS | SEC-XSS-01..08 | corpus in all fields, URL schemes, third-party image policy, innerHTML ban, export headers | NFR-SEC-3, FR-SRC-7 |
| HDR | SEC-HDR-01..03 | CSP/HSTS/nosniff/frame-ancestors/referrer on staging, no-store | NFR-SEC-4 |
| SSRF | SEC-SSRF-01..12 | section 9 list; 12 `trust_env=False` (proxy environment variables ignored) and `is_global` allowlist rejecting 6to4/Teredo | NFR-SEC-5, FR-TECH-1 |
| UPL | SEC-UPL-01..10 | section 10 list; 10 parser child process has empty env, no DB handle, pipe-only IO and rlimits | FR-RES-1..2, NFR-SEC-9 |
| AI | SEC-AI-01..10 | injection fixtures (job, resume, feed), exfil links, schema break, quota, kill switch, no-log of prompts | FR-AI-*, NFR-SEC-10, FR-TECH-6 |
| APR | APR-T-01..69 (canonical IDs; TEST_STRATEGY adopts them) | section 13; 47 (GUC spoof), 49 (no app-role INSERT on approvals/audit), 50 (hand-inserted approval, runnable form), 51 (PUBLIC cannot execute), 52 (search_path shadowing), 53 (expiry/revoke resets status), 54 (one invalidation test per document-changing path), 55 (state machine and `gate_confirm_applied`), 56 (destination mirror equality), 57 (`gate_owner` attributes), 58 (employer page opens with noopener,noreferrer); second review: 59 (context proof required), 60 (SQL-only attacker simulation, residual asserted), 61 (user B calls every gate function with A's ids), 62 (lock order: delete-vs-consume, revoke-vs-consume), 63 (create over expired live approval), 64 (leaving gated statuses), 65 (`application_events` trigger-only), 66 (destination URL validation and default), 67 (`security_invoker` views); security re-review: 68 (GUCs tampered mid-request: `ctx_invalid`), 69 (listing-host re-check at version creation) | FR-APR-*, FR-APP-1/3/5 |
| AUD | SEC-AUD-01..06 | chain verification, grants, trigger, admin action audited, details allowlist, hashed email | FR-APR-8, FR-ADM-1.3 |
| ADM | SEC-ADM-01..03, SEC-ADM-04a..c, SEC-ADM-05 | no user content in admin API, source enable constraint, audit of admin writes; SEC-ADM-04a every admin write without `admin_reauth` (password re-entry <= 5 min) is rejected; 04b admin HTTP routes are disabled (startup refuses to enable, routes absent) in staging/production until TOTP exists; 04c `allowed_hosts` edit needs a second confirmation and is audited; admin accounts creatable only via CLI allowlist; SEC-ADM-05 (M-11) each owner-CLI admin command (source enable/disable/edit incl. the two-step `allowed_hosts` confirmation, report resolve, takedown, queue retry, suspend/unsuspend, cancel deletion request) enforces the same validations and appends the same audit action and `details` keys as the matching EP-ADM write | FR-ADM-1, FR-AUTH-7, TB-7 |
| RL | SEC-RL-01..07 | auth/search/export/upload/AI limits, 429 with Retry-After, victim lockout behavior, resend limits; 05 forwarded IP trusted only when the rewrite shared-secret header verifies (otherwise per-IP limits are off and only per-account/per-email limits apply); 06 login limiter keyed on submitted normalized email whether or not the account exists, per-target-email limits on register/resend/forgot; 07 IPv6 aggregated by /64 and limiter keys are HMACs with the S4 pepper | NFR-SEC-6 |
| LOG | SEC-LOG-01..06 | marker injection into logs and error monitor, email template safety, newline escape, frontend console; 06 allow-list logging (a non-allow-listed field never appears) and `last_error`/`error_summary` hold exception class and stable code only | NFR-PRIV-2 |
| SEC (secrets) | SEC-SEC-01..06 | secret scan, startup check, fixtures free of real data, no secret in `VITE_*`, preview isolation; 06 `app_migrator` credential absent from API/worker runtime environments | NFR-SEC-7 |
| OPS | SEC-OPS-01 | the outbox email adapter is DEV-ONLY: startup refuses it in staging/production | NFR-SEC-7, FR-AUTH-2 |
| SC | SEC-SC-01..04 | dependency audit (pip-audit, npm audit) fails on high, lockfiles present and used with frozen install, CI actions pinned by SHA, SBOM generated | NFR-SEC-8 |
| RD | SEC-RD-01..14 | section 15.3 | NFR-PRIV-1/3, FR-PRIV-1/2 |
| ERR | SEC-ERR-01 | 500 body generic, no stack trace, request id present | API 1.5 |

Dependency and supply chain (NFR-SEC-8)
- Locked dependencies with hashes where supported; frozen installs in CI (`uv sync --frozen`, `npm ci`). Free scanners: `pip-audit`, `npm audit`, OSV-Scanner, GitHub Dependabot alerts/updates (availability on the repo plan UNVERIFIED), `gitleaks` for secrets, CodeQL for public repos (UNVERIFIED for private). CI fails on high/critical without a dated exception recorded in the decision log.
- Review `npm` install scripts (`--ignore-scripts` in CI where possible); minimal dependencies; no new dependency without a stated reason; typosquat check on additions.
- GitHub Actions pinned to commit SHAs; minimal `GITHUB_TOKEN` permissions; no secrets exposed to workflows from forks; branch protection with required checks (NFR-QA-1).
- Base image pinned by digest, non-root user, image scan (Trivy, free) in CI.
- Dependabot/Renovate PRs are reviewed like any code; auto-merge disabled.

## 18. Launch blockers by phase

A blocker means the phase exit is not granted (ROADMAP rule) until evidence is recorded. The security reviewer may block progression on a failed critical invariant.

Phase 0 (current)
- B0-1 Independent review of this threat model (ROADMAP M0.3: fresh-context agent plus owner spot-check) and resolution of findings F-1 to F-12 (status in section 19).
- B0-2 Owner answers Q-1 (budget), Q-3 (SLAs/controller role), Q-5 (scanning) or defers explicitly with consequences recorded.
- B0-3 Data inventory v0 and policy document drafts exist (FR-PRIV-3 needs real documents to version).
- B0-4 Admin authentication strength: DECIDED (D8): CLI allowlist accounts, `admin_reauth`, HTTP admin routes disabled in staging/production until TOTP. Record in `docs/DECISIONS.md`.

Phase 1 (staging; synthetic or owner-only data)
- B1-1 Cookie/rewrite/IP spike M1.1 proven, or fallback chosen (ADR 0007); RLS plus pooling spike proven (SEC-TEN-04).
- B1-2 All Phase 1 SEC tests green in CI: AUTH, SES, CSRF, AUTHZ, TEN, DB (SEC-DB-01..19; the identity definers, context proof, sealed email secrets, rate-limit definer, listing-host allowlist, privilege matrix and deletion tests are Phase 1), INJ, XSS, HDR (staging), SSRF (adapter), LOG, SEC (secrets), RL, AUD, ADM (incl. SEC-ADM-05 for the CLI).
- B1-3 Secret scan and dependency audit green; no unaccepted high findings.
- B1-4 Route-policy test and cross-user matrix cover 100% of routes/tables.
- B1-5 Jobicy Terms read by the owner and the outcome recorded in `docs/DECISIONS.md` (INTEGRATIONS E1; ROADMAP gate E-1; owner blocker B-03) before live ingestion anywhere but a developer machine, before storing ingested jobs in any shared DB, and before any public display. Phase 1 never creates a Jobicy account or key; development on fixtures is not blocked.
- B1-6 Export and deletion work end-to-end with the RD tests for Phase 1 datasets.
- B1-7 Only synthetic data and owner test accounts on staging; no invitations to real users. Registration is invite-only/owner-only (SEC-AUTH-10).
- B1-9 Admin HTTP routes disabled in staging/production (SEC-ADM-04b); outbox email adapter refused outside dev (SEC-OPS-01).
- B1-8 Backup note: statement of what exists at $0 and that restore is unproven (ROADMAP Phase 1 exit 11; the restore drill is NFR-REL-2, Phase 5, not Phase 1).

Phase 2
- B2-1 Upload suite green (SEC-UPL-01..09) and parser sandbox limits verified by test.
- B2-2 Prompt-injection suite green in CI [L], and one recorded manual real-provider run [B$] (BLOCKED-ON-BUDGET: needs Q-1 and authorization B-11 with a spend cap) (NFR-SEC-10).
- B2-3 Consent flow for model processing implemented; U-3 decision recorded or AI disabled for real user data.
- B2-4 Object access tests (cross-user, unauthenticated, expiry).
- B2-5 Q-5 decision recorded; accepted-risk statement for no malware scanning if applicable.

Phase 3
- B3-1 All APR-T tests pass including APR-T-01 (100 x 50 race, production-sized pool), APR-T-47 (GUC spoof by `app_api` fails), APR-T-49..52 (no INSERT on approvals, hand-inserted row in runnable form, PUBLIC cannot execute, search_path shadowing) and APR-T-59..69 (context proof, SQL-only attacker simulation, ownership predicate, deadlock tests, create over expired approval, leaving gated statuses, transition log, destination validation, security_invoker views, GUC tampering mid-request, listing-host re-check); F-4 is resolved by design (D6) and must be evidenced by these tests.
- B3-2 Security review focused on the approval path by a non-author.
- B3-3 Copy audit (APR-T-32): no wording equating handoff with submission.

Phase 4
- B4-1 SSRF suite for feed fetching green; allowlist by exact feed URL.
- B4-2 Injection fixtures in feed items green; no remote resource load.
- B4-3 License check per feed before storing full text (INTEGRATIONS C).

Phase 5 (before any public or real-user beta)
- B5-1 Restore drill from a real backup meets RPO/RTO; evidence stored (NFR-REL-2). Without it, no real user data.
- B5-2 MFA/TOTP for admin (and available to users), session management UI. TOTP must exist before ANY non-synthetic data and before admin HTTP routes are enabled, so it may land before the rest of Phase 5.
- B5-3 ODPC registration status determined and acted on (U-2).
- B5-4 NFR-PRIV-4 written legal assessment covering U-1 to U-15 as applicable, statute text read from a primary source, owner sign-off; DPIA if required (U-6).
- B5-5 Breach response runbook and breach-reporting path tested (U-5), contacts documented.
- B5-6 Log-scrub test on staging samples; error monitor PII scrubbing verified (SEC-LOG).
- B5-7 External or structured security review with zero open critical/high (NFR-SEC-12), stating clearly whether it was independent.
- B5-8 Sub-processor list and final Terms/Privacy published (NFR-PRIV-5).
- B5-9 Threat model refreshed against the as-built system (this file's version bumped).
- B5-10 Deletion drill including backup window and RD-DEL-6.
- B5-11 Production secrets in host secret store; rotation rehearsed; 2FA on all provider accounts.
- B5-12 Owner authorization recorded for production and paid items (C-4).
- B5-13 Revisit the cross-tenant read/write residual under SQL-only compromise of the API role (RK-14, DECISIONS D-013): before any real-user beta, either implement proof-bound reads (definer functions requiring `p_ctx`) for the P3-class tables `applications`, `application_versions`, `approvals` (and consider profile tables), or record the owner's explicit acceptance with date. Not passable by an agent.

Phase 6
- B6-1 Two weeks with no Sev-1, no cross-user defect, zero `applied_confirmed` without consumed approval (APR-T-34 query output recorded).
- B6-2 Incident log reviewed; open findings dispositioned.

Phase 7: each expansion requires its own threat-model delta; any outbound submission integration (FR-APP-6) requires a fresh security review and cannot ship without the whole APR-T suite re-run.

## 19. Findings and their status (refreshed 2026-10-11 after remediation D1-D12)

Status vocabulary: RESOLVED = fixed in the documents (design level; not implemented or tested); RESOLVED BY DESIGN = the design changed, tests still PLANNED; ACCEPTED = residual risk accepted (see section 20); OPEN = still to do, with owner of the fix. Nothing here is test evidence.

| ID | Sev | Finding | Status |
|---|---|---|---|
| F-1 | High (process) | Legacy local-first documents contradicted the SaaS design | RESOLVED: archived under `docs/legacy-local-first/`. Remaining: PROGRESS.md and SESSION_HANDOFF.md refresh (owned by the implementation/QA agent) and the new `docs/DECISIONS.md` log. |
| F-2 | Medium | ADR location inconsistent | RESOLVED (D5): ADRs live in `docs/decisions/`; CLAUDE.md, `docs/agents/domain.md` and ROADMAP updated; `docs/DECISIONS.md` is the owner-decision log; `CONTEXT.md` does not exist and is created lazily. |
| F-3 | Medium | CLAUDE.md stack/Q-7 open | RESOLVED: Q-7 closed in PRD; CLAUDE.md states the stack decision and points at the server-side gate. |
| F-4 | High | Gate-context GUC could be set by a compromised API session | RESOLVED BY DESIGN (D6): `current_user = gate_owner` trigger, GUC bypasses removed, state machine; APR-T-47/49..52 PLANNED. |
| F-5 | Medium | `approvals_consume` trusted caller-supplied `p_user` | RESOLVED BY DESIGN for the parameter (user derived from `app.user_id`, DB-side bindings); residual ACCEPTED (RK-1). |
| F-6 | High | Admin role without MFA until Phase 5 | RESOLVED BY DESIGN (D8): CLI allowlist, `admin_reauth`, admin HTTP routes disabled in staging/production until TOTP, TOTP before any non-synthetic data; SEC-ADM-04a..c PLANNED. |
| F-7 | Medium | Deletion/backup resurrection conflict | RESOLVED BY DESIGN: RD-DEL-6 with the ledger stored outside the restored database; manual dumps disclosed; drill in Phase 5 [B$]. |
| F-8 | Low | Re-auth inconsistency (PRD vs ADR/API; export) | RESOLVED: PRD FR-APR-2 and FR-PRIV-1 now require re-auth; mandatory for `GET /me/export` (D10). |
| F-9 | Medium | SECURITY DEFINER functions lacked search_path, PUBLIC revoke, RLS statement | RESOLVED BY DESIGN (D6, tightened by M-1/M-3): DB 2.4 and 8.3 carry the template (`search_path = pg_catalog, pg_temp`, explicit ownership predicate); SEC-DB-03/04/08, APR-T-51/52/61 PLANNED. |
| F-10 | Low | Third-party `companyLogo` URLs | RESOLVED (D10): `company_logo_url` removed from `NormalizedJob`; no logos in Phase 1. |
| F-11 | Low | `NormalizedJob` vs DB 5.3 enum mismatch; raw HTML retention | PARTLY RESOLVED: raw description HTML retained only as a hash (D12); enum reconciliation is in INTEGRATIONS/DB (owned by others): verify. |
| F-12 | Low | `rate_limit_buckets.key_hash` unkeyed | RESOLVED BY DESIGN (D9): HMAC with S4 pepper, in the secret inventory (section 11). |
| F-13 | Low | EP-PRIV-05 token properties; EP-PRIV-06 numbering gap | RESOLVED (docs): API_SPEC EP-PRIV-05 now specifies the token (32 random bytes, SHA-256 at rest in `deletion_requests.status_token_hash`, 60-day validity, status-only, fragment link) and EP-PRIV-06 exists. |
| F-14 | Low | Breached-password list source/update process unspecified | OPEN: name the list and cadence in ARCH or the implementation plan. |
| F-15 | Info | Test column empty; `docs/sources/` and data inventory missing | PARTLY RESOLVED: `docs/sources/jobicy.md` exists; `docs/DATA_INVENTORY.md` being created; this file's SEC/APR-T catalogue is canonical and TEST_STRATEGY adopts it. Test column is the QA agent's. |
| F-16 | Info | Legacy penalty/72-hour statements came from a vendor summary | ACCEPTED: legacy file archived; this file treats them as UNVERIFIED. |
| F-17 | Medium | Pre-auth lookups needed broad SELECT on credential columns | RESOLVED BY DESIGN (D10): narrow definer lookups, REVOKE SELECT on `password_hash`/token-hash columns, column-level grants on `users` (SEC-DB-05/06). |
| F-18 | Medium | Transaction-local GUC handling unspecified | RESOLVED BY DESIGN (D10): `set_config(..., true)` only, explicit transactions, leak tests (SEC-DB-07). |
| F-19 | Medium | Rate-limit trust in forwarded IP behind the Vercel rewrite | RESOLVED BY DESIGN (D9): shared-secret header; otherwise per-IP limits are off and this is stated; M1.1 spike confirms. |
| F-20 | Low | Outbox email adapter could run outside dev | RESOLVED BY DESIGN (D10): startup refuses it in staging/production (SEC-OPS-01). |
| F-21 | High | (Second review H-1) A SQL-only compromise of `app_api` could insert sessions/tokens/users and drive the gate by setting GUCs | RESOLVED BY DESIGN (option a), completed by the re-review: identity and gate writes only through definers verifying a `K_gate` context proof minted from the in-memory request principal (N-2); INSERT/UPDATE revoked (DB 2.1, 2.5, 3.6); raw one-time tokens exist only as worker-sealed ciphertext, so "cannot issue or obtain tokens" now holds (N-1). Residuals stated: RK-1 (full API compromise), RK-13 (password hashes under full compromise), RK-14 (cross-tenant read/write of ordinary rows), RK-15 (audit appends), RK-16 (proof replay window), RK-17 (full worker compromise opens in-flight sealed tokens), RK-18 (arbitrary job enqueueing, increment-only rate-limit inflation, worker writes to G tables); RK-14, RK-15 and RK-18 form the owner decision D-013 (PROPOSED, B5-13). APR-T-59/60/68, SEC-DB-09/15/17/18 PLANNED. |
| F-22 | High | (H-2) `delete_user(p_user)` and `user_set_status(p_user)` let a compromised caller delete or suspend any account | RESOLVED BY DESIGN: `delete_user(p_request)` derives the target from an aged queued request, requires `deletion_requested` and revoked sessions, single-use, rate-limited; `user_set_status`/`session_revoke_all` self-only, other-user changes CLI-only (DB 3.6, 6.3). SEC-DB-13/14 PLANNED. |
| F-23 | Medium | (M-1..M-5, M-7, M-8, L-1, L-2) Definer template, views, ownership predicate, privilege matrix, audit allowlist, grantee contradictions, lock order, TRUNCATE, role hygiene | RESOLVED BY DESIGN in DB 2.1 to 2.6, 6.2; tests SEC-DB-08..12, APR-T-61, 62, 67 PLANNED. |
| F-24 | Medium | (M-6, M-9, M-10, M-11, M-12, M-13, L-4, L-6) Denial-audit rule, create over expired approval, takedown, CLI admin parity, runnable hand-insert test, destination safety, leaving gated statuses, transition log | RESOLVED BY DESIGN (DB 5.4, 6.2, 8.1 to 8.3; IMPLEMENTATION_PLAN P1-T22A); tests APR-T-50 (reworded), 63 to 66, SEC-DB-16, SEC-ADM-05 PLANNED. D-001 gains the destination question. |
| F-26 | High | (Security re-review N-1 to N-4, L-a to L-c) Raw one-time tokens readable in the queue; proofs mintable from tampered GUCs; audit owner detection by caller; job URLs not tied to the source's hosts; logout deleted rows; reset audited by the API; proof field encoding ambiguous | RESOLVED BY DESIGN: sealed `send_email` secrets nulled on terminal state (DB 6.1); proofs minted only from the in-memory principal (DB 2.5); one audit wrapper per owner role (DB 6.2); `sources.listing_hosts` checked at ingestion, by trigger and at version creation (DB 5.3, 8.1); logout through `session_revoke`; reset audited by `password_reset_complete`; length-prefixed proof encoding with golden vectors; rate-limit counters writable only through definers. Tests SEC-DB-12, 15, 17, 18, 19, APR-T-60, 68, 69 PLANNED. PyNaCl is a new backend dependency (ADR 0009, DECISIONS D-014 PROPOSED). |
| F-25 | Low | (L-3, L-5, L-7) Live-AI tag, stale references, undisclosed script runs | RESOLVED (docs): [B$] everywhere for the Phase 2 live trial; references refreshed; DECISIONS records the Jobicy check-script runs and the GitHub Actions minutes status. |

## 20. Risk register (accepted or open residual risks)

| ID | Risk | Disposition |
|---|---|---|
| RK-1 | A full compromise of the API process (code execution; `K_gate` in memory) can act as any user through every function the API can call: create sessions, set re-auth, create and consume approvals for any user's `ready_for_review` application (handoff opens a page; nothing is submitted), request deletion of any account (purged after the 60-minute grace unless the owner cancels). It cannot write approval or audit rows directly, skip the state machine, rewrite bindings or change roles | Inherent to the design (the API process is the trust anchor); detection: audit review, deletion-request spike alert in Phase 5 |
| RK-2 | Hash-chain audit tail deletion by DB admin undetected without external anchor | Accepted until Phase 5 anchoring |
| RK-3 | No malware scanning of uploads at $0 | Accepted if Q-5 = no; sandboxed parsing |
| RK-4 | Per-account login limits enable victim throttling | Accepted; delay-based, not lock |
| RK-5 | Prompt injection cannot be fully eliminated | Mitigated by capability separation; user review |
| RK-6 | Free-tier provider security/backup guarantees unknown | Synthetic data only until verified |
| RK-7 | Worker role can set `app.user_id` for any user (RLS residual as RK-14 for the tables it can reach; G-table writes are RK-18) | Accepted; worker has no gate access, no `K_gate`, and `delete_user` only acts on aged, user-requested, rate-limited requests |
| RK-8 | Provider-side processing/retention of personal data (host, email, AI) unknown | Open; U-1, U-3 |
| RK-9 | Misleading look-alike text in upstream job data | Accepted; attribution and canonical link shown |
| RK-10 | Agent-written code and agent-run reviews may share blind spots | Mitigated by an owner spot-check at phase exits; "independent" means fresh-context agent plus owner spot-check, not an external audit; NFR-SEC-12 is the only truly external control |
| RK-11 | Free-tier staging mistaken for production | Synthetic data only, no real-user invitations before NFR-PRIV-4 and a restore drill (PRD C-8) |
| RK-12 | Manual `pg_dump` copies are extra PII copies | Encrypt, store off-laptop, delete on schedule; disclosed in the privacy policy |
| RK-13 | `auth_lookup_user` returns `password_hash` to the API process; a full API compromise can retrieve any user's Argon2id hash for offline cracking (a SQL-only attacker cannot, it lacks the proof) | Accepted; Argon2id parameters at or above the OWASP floor, password minimum 12 with a breached list; rotation of all passwords is the incident response |
| RK-14 | SQL-only compromise of `app_api`/`app_worker` can set `app.user_id` and READ and MODIFY other users' ordinary RLS-protected rows (profile, job states, reports, application drafts/versions before approval; approvals and audit read-only); user ids are enumerable | PROPOSED for owner acceptance for beta only (DECISIONS D-013); launch blocker B5-13 to revisit proof-bound reads for applications, application versions and approvals. Not accepted by any agent |
| RK-15 | Same attacker can append allowlisted, non-approval audit events into any user's chain (forged low-value events; existing rows cannot be altered) | Open; part of D-013 |
| RK-17 | A full compromise of the worker process (code execution; `EMAIL_SEAL_PRIVATE_KEY` in memory) can open the sealed tokens of `queued`/`running` `send_email` rows and so complete a pending password reset or verification, and can send mail; it still cannot mint context proofs, call gate functions or read sealed rows that already reached a terminal state (their ciphertext is NULL) | Accepted as inherent (the worker must read the token to send it); bounded by short token expiry and prompt sending; detection through `worker.email_sent` audit and reset notifications |
| RK-18 | SQL-only compromise: `app_api` can enqueue arbitrary background jobs (including `send_email` rows with a plaintext it sealed itself: fixed template to an existing account with a token value the database does not recognise; `delete_account` rows that `delete_user` refuses unless its preconditions hold; extra `ingest_source` runs); `app_api` can inflate rate-limit counters through `rate_limit_hit` but no longer reset or delete them; `app_worker` can insert or alter rows in the G tables it is granted (`jobs` within the `listing_hosts` URL constraint, `source_runs`, source health columns), which every user sees | PROPOSED for owner acceptance with RK-14 (DECISIONS D-013); not accepted by any agent |
| RK-16 | A context proof observed in transit could be replayed for the same op and object within its 60 s window | Mitigated: server-side binding (no proof in `pg_stat_activity` text), never logged, op/subject/session/`reauth_at` binding, single-use semantics of consume; accepted |

## 21. Maintenance

- Update this file at every phase exit (threat model refresh required at Phase 5, B5-9). Record test run results in `docs/PROGRESS.md`; never in this file as claims without command output.
- Any new data flow, outbound capability, third-party processor, or new stored data class requires a delta to sections 2, 4 and 15 in the same change.
- Sources fetched for this document (2026-10-11): https://www.odpc.go.ke/ ; https://www.odpc.go.ke/report-a-data-breach/ ; https://dataportal.odpc.go.ke/ . Attempted and blocked (HTTP 403, not read): https://new.kenyalaw.org/akn/ke/act/2019/24/eng@2022-12-31 ; https://kenyalaw.org/kl/fileadmin/pdfdownloads/Acts/2019/TheDataProtectionAct__No24of2019.pdf ; https://www.kenyalaw.org/lex//actview.xql?actid=No.%2024%20of%202019 . Design facts come from the repository documents listed at the top; OWASP guidance is cited only as already recorded in ARCH/ADR 0003 and was not re-fetched here.
