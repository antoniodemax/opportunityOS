# API Specification: Opportunity OS

Status: draft v0.4 (2026-10-11, planning-gate remediation applied: D2, D3, D6 to D11; second security review applied: H-1, H-2, M-6, M-7, M-10, M-11, M-13, L-5; security re-review applied: N-1, N-2, N-4, L-a, L-b; planning-gate follow-up applied: EP-PRIV-05 token moved from the URL path to the fragment and POST body, fixed rate-limit scope list), for independent review. Architecture: `docs/ARCHITECTURE.md`. Schema: `docs/DATABASE_SCHEMA.md`. Requirements: `docs/PRD.md`. Section numbers are referenced from the PRD traceability table.

Phase 1 endpoints are specified fully. Phase 2 to 4 endpoints are listed with contract intent (sections 9 to 12) and are finalized at the start of their phase. Endpoint ids `EP-<AREA>-<nn>` are stable and are what tests reference.

## 1. Conventions

### 1.1 Base, versioning, format
- Base path `/api/v1`. The SPA calls the relative path (same-origin by proxy or dev server, ARCHITECTURE 7.8). A breaking change creates `/api/v2`; additive changes do not.
- JSON only (`application/json; charset=utf-8`) for request and response bodies. Requests with another content type to a body-bearing endpoint get `415`. Unknown request fields are rejected (`422`, `extra=forbid`).
- Timestamps ISO 8601 UTC with `Z`. Ids are UUID strings. Enumerations are lowercase snake_case strings.
- OpenAPI is generated from the Pydantic models and served only in development and test (404 in staging and production, see ARCH 7.9); the spec is published as a CI artifact; a CI check fails if the generated spec drifts from the committed `backend/openapi.json` snapshot.

### 1.2 Authentication and sessions
- Cookie `__Host-session` (HttpOnly, Secure, SameSite=Lax, Path=/). No bearer tokens, no tokens in JS-accessible storage (FR-AUTH-3).
- Unsafe methods on authenticated routes also need `X-CSRF-Token` (section 1.3).
- Server clocks: idle 30 min sliding, absolute 8 h by default (ARCHITECTURE 7.1). Expired or revoked session returns `401 SESSION_EXPIRED`.
- Re-auth: `POST /auth/reauth` (password re-entry, verified in the API) sets `reauth_at` through the definer `session_set_reauth` (DATABASE_SCHEMA 3.6); routes marked "reauth" (policy `verified+reauth` or `admin_reauth`) require `reauth_at` within 5 minutes else `401 REAUTH_REQUIRED`. Re-auth is mandatory for approval creation (EP-APR-02), `GET /me/export`, account deletion, password change, `confirm-applied` and every admin write. Failed re-auth attempts share the login failure counter of the account (section 1.7).
- Sessions are revoked server-side on logout, password change/reset, email verification, account suspension and deletion request (D10). A suspended account's next request returns `401 SESSION_EXPIRED`.
- Every identity, session, token, account-status and gate write is performed by a database definer function that also verifies a short-lived context proof minted by the API process (DATABASE_SCHEMA 2.5). This is invisible to clients; a proof failure (normally only a session that just expired or a re-auth that just went stale) maps to `401 SESSION_EXPIRED` or `401 REAUTH_REQUIRED`.
- Registration is invite-only (or owner-only) until NFR-PRIV-4 passes; the mode is in `GET /meta/features` (EP-META-01).

### 1.3 CSRF and origin checks (FR-AUTH-5)
All `POST/PUT/PATCH/DELETE` requests are rejected with `403 CSRF_FAILED` when: `Sec-Fetch-Site` is `cross-site`; or `Origin` (else `Referer`) is missing, `null` or not allowlisted; or (authenticated routes only) `X-CSRF-Token` is missing or does not equal HMAC(session id). The token is returned by `POST /auth/login` and `GET /auth/session`. `GET`/`HEAD`/`OPTIONS` never change state.

### 1.4 Validation (NFR-SEC-3)
Pydantic v2 request models: max lengths on all strings and lists, URL schemes limited to http/https for profile links, and https only for any URL that can become an application destination (user-entered employer URL, `apply_url`, `canonical_url`; http is rejected with `422`), closed enums, numeric ranges, `extra=forbid`. Request body limit 1 MB (uploads use a separate Phase 2 route). Query parameters are validated by models; sort and filter keys come from fixed allowlists. Violations return `422 VALIDATION_ERROR` with per-field details.

### 1.5 Error format
Every non-2xx response, including 404 and 500:
```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Human-readable, safe, no internals.",
    "request_id": "01J...",
    "details": [ { "field": "email", "code": "invalid_format", "message": "..." } ]
  }
}
```
`details` is optional. `message` never echoes secrets, other users' data, SQL or stack traces. Messages for auth failures are uniform. Stable codes:

| HTTP | code | Use |
|---|---|---|
| 400 | BAD_REQUEST | malformed JSON, bad cursor |
| 401 | UNAUTHENTICATED, SESSION_EXPIRED, REAUTH_REQUIRED, INVALID_CREDENTIALS | |
| 403 | FORBIDDEN, CSRF_FAILED, EMAIL_NOT_VERIFIED, POLICY_ACCEPTANCE_REQUIRED, ACCOUNT_SUSPENDED | |
| 404 | NOT_FOUND | also for other users' objects (no existence leak) |
| 409 | CONFLICT, VERSION_CONFLICT, ALREADY_CONSUMED, APPROVAL_INVALIDATED | `ALREADY_CONSUMED`: approval already used. `APPROVAL_INVALIDATED`: approval was revoked or invalidated by an edit (`details[].code` = `revoked` or `invalidated`); the application is back at `ready_for_review` |
| 410 | APPROVAL_EXPIRED | TTL passed (database clock); application is returned to `ready_for_review` |
| 412 | PRECONDITION_FAILED | `If-Match` mismatch |
| 405 | METHOD_NOT_ALLOWED | `Allow` header set |
| 415 | UNSUPPORTED_MEDIA_TYPE | |
| 422 | VALIDATION_ERROR, UNSUPPORTED_CLAIMS_UNRESOLVED, APPROVAL_HASH_MISMATCH, DESTINATION_NOT_ALLOWED (Phase 3: a listing-derived destination whose host is not in the source's `listing_hosts` or that no longer equals the job's URL, EP-APP-05) | `APPROVAL_HASH_MISMATCH` also covers a database binding mismatch (version, job or destination differ from the approval) |
| 429 | RATE_LIMITED | `Retry-After` header |
| 500 | INTERNAL_ERROR | generic |
| 503 | SERVICE_UNAVAILABLE, SOURCE_DISABLED | `Retry-After` when known |
Gate outcome mapping (EP-APR-02 to 05, EP-APP-03, EP-APP-10; one table, tests use these codes): `ok` 201/200; `expired` 410 APPROVAL_EXPIRED; `consumed` 409 ALREADY_CONSUMED; `revoked` or `invalidated` 409 APPROVAL_INVALIDATED; `hash_mismatch` or `binding_mismatch` 422 APPROVAL_HASH_MISMATCH; `not_found` (including other users' approvals and applications) 404; `invalid_transition` 422 VALIDATION_ERROR; `denied` with reason `ctx_invalid` 401 REAUTH_REQUIRED on re-auth routes, else 401 SESSION_EXPIRED; unresolved unsupported claims 422 UNSUPPORTED_CLAIMS_UNRESOLVED; missing/stale re-auth 401 REAUTH_REQUIRED; missing CSRF or non-interactive caller 403. Denial audit, one rule (DATABASE_SCHEMA 6.2, M-6): outcomes returned by a gate function are audited as `approval.denied` in that function's transaction; denials decided by the route handler before any gate function ran (hash mismatch against `preview_hash`, 404 from the scoped lookup, missing re-auth) are audited through `gate_record_denial` after rollback; CSRF and origin rejections happen in middleware before the handler and are logged (allow-listed fields), not written to the chain.
Registration (including invalid, missing or consumed invites and closed mode), verification resend and password forgot return the same `202` regardless of account existence (section 3). Admin routes while disabled (below) are not mounted and return `404 NOT_FOUND`.

### 1.6 Pagination
Keyset (cursor) pagination for collections that can exceed 100 rows (jobs, reports, audit, admin lists): query `limit` (default 25, max 100) and `cursor`. Response:
```json
{ "items": [ ... ], "next_cursor": "opaque-or-null", "approx_total": 1234 }
```
`cursor` is an opaque, URL-safe, signed blob encoding the sort key tuple and sort mode; a tampered or mismatched cursor returns `400 BAD_REQUEST`. Sorting is stable: every sort ends with `id` as tiebreaker (FR-DISC-4.2). `approx_total` is optional and may be an estimate. Small bounded collections (profile entities, sessions) return full arrays.

### 1.7 Rate-limit classes and client identity (NFR-SEC-6, D9)
Client IP trust. The API takes the client IP from the RIGHT-MOST `X-Forwarded-For` entry (the one appended by the trusted hop; entries to its left are client-supplied and ignored, RG2 M4), and only when the request also carries the shared-secret header (`X-Edge-Auth: <secret>`, constant-time comparison, secret in the secret inventory, rotated like other secrets) that the trusted proxy or edge adds. Whether the Vercel rewrite can add such a header is confirmed in the M1.1 spike. When the header is absent or wrong, the forwarded IP is ignored: per-IP limits are OFF and only per-account and per-normalized-email limits apply. This degradation is a documented property of staging until the spike proves the header path; it is not silent (a startup WARNING `settings.ip_limits_off:trusted_proxy_secret_unset` in staging/production and `GET /meta/features` field `ip_limits: false` in non-production), and the global `auth_login_global` ceiling applies meanwhile. The same verified header is the only condition under which an incoming `X-Request-Id` is trusted; otherwise the API generates one (RG2 M7).
Limiter keys. All keys are HMAC-SHA256 with the S4 limiter pepper (never raw emails or IPs, DATABASE_SCHEMA 3.5). Counters are incremented only through the increment-only definer `rate_limit_hit`; the API role cannot read, reset or delete them, and the scope argument must be one of the fixed scope names in DATABASE_SCHEMA 3.5 (one per counter in the table below), so no caller can create new scopes. IPv6 addresses aggregate to their /64. Emails are `lower(trim())` normalized.
| Class | Applies to | Default limit (per) |
|---|---|---|
| R-AUTH | register, login, verify, resend, forgot, reset, reauth | login: 5 ATTEMPTS per submitted normalized email per 15 min (every attempt counts, successful or not, and the count is taken BEFORE Argon2 so it also bounds hashing CPU; counted whether or not an account exists, so existence is not revealed by lockout behavior) plus 20 attempts per IP /64 per 15 min when IP limits are on; reauth counts FAILURES only, on the same per-email login counter, and a reauth failure that exceeds it revokes the session making the attempt (429), so further guesses need a fresh, attempt-counted login; register, resend and forgot: 3 per target normalized email per hour plus 5 per IP /64 per hour per route when IP limits are on; when IP limits are off, login, register, forgot and resend instead share one global ceiling `auth_login_global` of 300 per minute; verify and reset: the token shape is validated first and a malformed token gets `400` without being counted; 10 per IP /64 per hour when IP limits are on (well-formed tokens), and a global ceiling `auth_verify_reset_global` of 600 per minute that counts only well-formed but invalid (unknown, used or expired) tokens (RG2 M1-M3, 2026-10-12) |
| R-READ | authenticated GETs | 300 per user per minute |
| R-WRITE | authenticated unsafe methods | 120 per user per minute |
| R-SEARCH | `GET /jobs` | 60 per user per minute |
| R-EXPORT | export | 3 per user per day |
| R-AUTH (deletion status) | EP-PRIV-05 `POST /me/deletion-status` (scopes `priv_deletion_status_ip`, `priv_deletion_status_global`) | 10 per IP /64 per hour when IP limits are on; when they are off, one global ceiling of 60 per minute counted only for well-formed tokens (RG5, migration 0009; a malformed token is a 404 before any database work). The 256-bit token stays the protection against guessing; the ceiling bounds database work. Accepted risk (RG5 L2): while IP limits are off, any single client can exhaust the shared ceiling and make the status page answer `429` for everyone for up to a minute; this is a denial of a convenience page only (the deletion itself proceeds) and ends when `TRUSTED_PROXY_SECRET` enables per-IP limits |
| R-ADMIN | `/admin/*` | 60 per admin per minute |
| R-AI, R-UPLOAD | Phase 2 | set in Phase 2 |
Values are configuration and revisited by load testing. Over limit returns `429 RATE_LIMITED` with `Retry-After`; unauthenticated lockout responses are identical for existing and unknown accounts. Argon2 hashing is capped by a global semaphore (2 to 4) and runs off the event loop (ARCHITECTURE 7.1), so a login flood degrades into `429`/`503`, not a stalled API.

### 1.8 Concurrency and idempotency
- Mutable entities exposing `version`/`lock_version` accept `If-Match: "<version>"`; mismatch returns `412`. Required for application drafts (FR-APP-4.3); optional for profile entities (last write wins in Phase 1).
- Approval consume is naturally idempotent-safe: the second call returns `409 ALREADY_CONSUMED`.
- `Idempotency-Key` header is not used in Phase 1.

### 1.9 Standard response headers
`X-Request-Id`; `Cache-Control: no-store` on all authenticated and auth responses; security headers (HSTS, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `frame-ancestors 'none'`) from the edge and API (NFR-SEC-4).

## 2. Authorization levels

Each route declares exactly one policy; a CI test enumerates routes and fails otherwise (NFR-SEC-1.1).

| Level | Meaning | Failure |
|---|---|---|
| `public` | no session | n/a |
| `session` | valid session, email may be unverified | 401 |
| `verified` | valid session, email verified, current policies accepted, account active | 401 / 403 EMAIL_NOT_VERIFIED / 403 POLICY_ACCEPTANCE_REQUIRED |
| `verified+reauth` | `verified` plus recent re-auth (code identifier `verified_reauth`; the same name is used in every document) | + 401 REAUTH_REQUIRED |
| `admin` | `verified` and `role='admin'`; read-only admin routes | 403 FORBIDDEN |
| `admin_reauth` | `admin` plus password re-entry within the last 5 minutes (`reauth_at`); required for every admin write (D8) | 403 FORBIDDEN / 401 REAUTH_REQUIRED |
Admin availability (D8): admin accounts exist only through the owner CLI allowlist. Admin routes are not mounted (404) in staging and production unless `ADMIN_API_ENABLED=true`, which startup refuses until admin TOTP (EP-AUTH-12) is implemented and enrolled for the admin account; TOTP is pulled forward to before any non-synthetic data is held. Until then admin operations (source enable/disable and edit, report resolve, takedown, queue retry, suspend/unsuspend, cancel a deletion request) run through the owner CLI as `app_migrator`, with the same validations and the same audit actions and `details` as the matching EP-ADM write (IMPLEMENTATION_PLAN P1-T22A, SEC-ADM-05). Local and CI environments may enable the routes for tests. When enabled, admin routes call `admin_owner` definer functions with an `admin` or `admin_reauth` context proof (DATABASE_SCHEMA 2.4); the API role has no direct write access to `sources`, `jobs`, `job_tombstones`, other users' `job_reports`, or dead-letter requeue.
Object-level rule: for every `{id}` route on a user-owned resource, the repository is queried with the caller's scope; absence for the caller returns `404`. Admin routes never accept a `user_id` that bypasses this for profile, resume or draft content.

## 3. Auth endpoints (Phase 1)

| ID | Method and path | Policy | CSRF | Rate | Request | Response | FR |
|---|---|---|---|---|---|---|---|
| EP-AUTH-01 | POST `/auth/register` | public | origin check | R-AUTH | `email`, `password`, `terms_version`, `privacy_version`, `invite_code` (required while mode is `invite_only`) | `202 {"status":"check_your_email"}` always identical | FR-AUTH-1, FR-PRIV-3 |
| EP-AUTH-02 | POST `/auth/verify-email` | public | origin check | R-AUTH | `token` | `204`; invalid/expired/used `400 BAD_REQUEST` with generic message | FR-AUTH-2 |
| EP-AUTH-03 | POST `/auth/resend-verification` | public | origin check | R-AUTH (per email and IP) | `email` | `202` identical | FR-AUTH-2 |
| EP-AUTH-04 | POST `/auth/login` | public | origin check | R-AUTH | `email`, `password` | `200 {user, csrf_token, email_verified, policy_acceptance_required}` + `Set-Cookie`; failure `401 INVALID_CREDENTIALS` uniform | FR-AUTH-3 |
| EP-AUTH-05 | POST `/auth/logout` | session | token | R-WRITE | none | `204`; `session_revoke` sets `revoked_at` on the current session (the row is not deleted; a replayed cookie gets `401 SESSION_EXPIRED`) and audits `auth.logout`; cookie cleared | FR-AUTH-3 |
| EP-AUTH-06 | GET `/auth/session` | session | n/a | R-READ | | `200 {user:{id,email,role,email_verified}, csrf_token, policy_acceptance_required}` | FR-AUTH-3, FR-PRIV-3 |
| EP-AUTH-07 | POST `/auth/password/forgot` | public | origin check | R-AUTH | `email` | `202` identical | FR-AUTH-4 |
| EP-AUTH-08 | POST `/auth/password/reset` | public | origin check | R-AUTH | `token`, `new_password` | `204`; all sessions of the user revoked; token single-use | FR-AUTH-4 |
| EP-AUTH-09 | POST `/auth/reauth` | session | token | R-AUTH | `password` | `204`; sets `reauth_at` | FR-PRIV-2, FR-APR-2 |
| EP-AUTH-10 | GET `/auth/sessions` | verified | n/a | R-READ | | list of own sessions (id, created, last_seen, coarse UA, current flag) | FR-AUTH-3.5 (Phase 5) |
| EP-AUTH-11 | DELETE `/auth/sessions/{id}` | verified | token | R-WRITE | | `204`; own sessions only | FR-AUTH-3.5 (Phase 5) |
| EP-AUTH-12 | POST `/auth/mfa/*` | reserved | | | | TOTP enrollment/challenge/recovery codes | FR-AUTH-6 (users: Phase 5; admin accounts: required before `ADMIN_API_ENABLED` and before any non-synthetic data, D8) |

Behavior notes
- Register: registration is invite-only until NFR-PRIV-4 passes (`REGISTRATION_MODE`, DATABASE_SCHEMA 3.7). A missing, invalid, expired, consumed or email-mismatched invite, or closed mode, returns the identical `202`, performs equal work and sends no email, so neither accounts nor invites can be probed. Password minimum 12 characters, maximum 128, rejected if on the local common/breached list (`422 VALIDATION_ERROR` with `details[].code = password_too_weak` and a reason, FR-AUTH-1.2). Both branches do equal work and return after enqueueing email, so timing and body do not reveal existence (FR-AUTH-1.1). Password is hashed with Argon2id. Policy versions must equal the current documents else `422`.
- Login: unknown email, wrong password and suspended account give the same error and similar timing (dummy-hash verification). Suspended accounts see the same message; the reason is only in the audit log. New session id on every login; any pre-existing cookie is ignored.
- Verify: the emailed link carries the token in the URL fragment (`/verify-email#token=...`), which browsers do not send to servers or in `Referer`; the SPA reads it, removes it from the address bar and history, and posts it in the JSON body. All sessions of the user are revoked on success (the user logs in again). Unverified users receive `403 EMAIL_NOT_VERIFIED` from every `verified` route (FR-AUTH-2.1).
- Reset: also marks all outstanding reset tokens consumed; `password_reset_complete` audits `auth.password_reset` in the same transaction (the API does not write that event itself). The reset link likewise uses the URL fragment (`/reset-password#token=...`).
- Emailed tokens (verify, reset, deletion status): the API never stores a raw token or link in readable form; the `send_email` job carries the token only sealed to the worker, and the worker nulls the ciphertext when the job ends (DATABASE_SCHEMA 6.1, ARCHITECTURE 5.1). Forgot and resend enqueue the same sealed job whether or not the account exists. Context proofs are minted from the authenticated request principal held in memory, never from database session settings (DATABASE_SCHEMA 2.5).
- Pre-auth lookups (session by token hash, user by email, token verification) and every identity write (registration with the invite check inside, session create/touch/re-auth/revoke, token issue, verify, reset, password change, deletion request) are performed by narrow database functions; the API role cannot read `password_hash` or token-hash columns and cannot insert or update `users`, `sessions` or `one_time_tokens` (DATABASE_SCHEMA 2.1, 3.6).

### 3.1 Meta endpoint
| ID | Method and path | Policy | Rate | Response | FR |
|---|---|---|---|---|---|
| EP-META-01 | GET `/meta/features` | public | R-READ (IP) | `200 {registration_mode: "closed"|"invite_only"|"open", email: bool (true only when EMAIL_ADAPTER=smtp with SMTP_HOST and SMTP_FROM; false with `EMAIL_ADAPTER=disabled` (development/test/staging only, refused in production), where no email is ever delivered: registration, resend and forgot still answer `202`, but verification cannot complete, so the SPA must say that email is unavailable in this environment), admin_api: bool, ip_limits: bool (key omitted in production), ai: bool, sources: ["jobicy"], policy_versions: {terms, privacy}}` (`sources` = keys of register-enabled sources, `policy_versions` = current versions; with no readable database they are `[]` and `null`, so the shape stays constant); constant shape, no per-user data, `Cache-Control: no-store`. The SPA uses it to show or hide the registration form and invite field and the admin area; it is a UX hint, never an authorization decision | FR-AUTH-1, FR-UX-1 |

## 4. Account, policy and privacy endpoints (Phase 1)

| ID | Method and path | Policy | CSRF | Rate | Notes | FR |
|---|---|---|---|---|---|---|
| EP-PRIV-01 | GET `/policies/current` | public | n/a | R-READ (IP) | current terms/privacy versions, effective dates, content hashes, URLs of the rendered pages; as served: `200 {policies: [{kind: "terms"|"privacy", version, effective_at, content_hash: lowercase hex SHA-256 of the exact document bytes, url: "/policies/<kind>/<version>" (app-relative SPA route)}]}` | FR-PRIV-3 |
| EP-PRIV-08 | GET `/policies/{kind}/{version}` | public | n/a | R-READ (IP) | document text for the SPA policy page: `200 {kind, version, effective_at, is_current, content_hash, draft: bool, text}`; `text` is the file whose SHA-256 the `policy_documents` row records (served only when the hash matches, else `404`); unknown kind/version `404`. `draft` is true while the text carries the B-09 marker "DRAFT, not legal advice"; the SPA then shows a fixed "DRAFT, not legal advice (B-09)" notice. The SPA renders `text` as plain text, never as HTML | FR-PRIV-3 |
| EP-PRIV-02 | POST `/me/policy-acceptances` | session | token | R-WRITE | body `{terms_version, privacy_version}`; must match current; idempotent | FR-PRIV-3.2, FR-AUTH-1.4 |
| EP-PRIV-03 | GET `/me/export` | verified+reauth | n/a (safe method, but `Sec-Fetch-Site` same-origin enforced and re-auth within 5 minutes required, so a stolen session cookie alone cannot exfiltrate the profile) | R-EXPORT | streams `application/json` attachment containing profile, preferences, job states, reports, match cache excluded; owner only; audited | FR-PRIV-1 |
| EP-PRIV-04 | POST `/me/deletion` | verified+reauth | token | R-WRITE | body `{confirm: "DELETE"}`; `202 {"status":"queued","expected_by": ts}`; calls `user_set_status` (self, reauth proof), which revokes all sessions immediately and creates the queued deletion request; purge runs after the grace period (default 60 min) through `delete_user` (DATABASE_SCHEMA 6.3) | FR-PRIV-2 |
| EP-PRIV-05 | POST `/me/deletion-status` | public | origin check + JSON-only (unauthenticated unsafe endpoint, 1.3) | R-AUTH (IP; scope `priv_deletion_status_ip`, 1.7) | optional status check using a token emailed at request time (no session exists afterwards). The token is NEVER in the URL path or query string (so it cannot reach access logs, proxies, browser history or `Referer`): the emailed link is `https://<app>/deletion-status#token=...`, the SPA reads and clears the fragment and sends body `{"token": "<token>"}`; response `200 {"status": "queued"|"purging"|"completed"|"cancelled"}`. Token: 32 random bytes (`secrets.token_urlsafe(32)`), only its SHA-256 stored in `deletion_requests.status_token_hash` (not readable by app roles; looked up through `deletion_status_lookup`), valid 60 days, sent to the user only through a sealed `send_email` job (never stored in readable form), multi-use read-only, reveals only `queued`/`purging`/`completed`/`cancelled` and nothing about the account; unknown or expired tokens return `404 NOT_FOUND`; `Cache-Control: no-store`, `Referrer-Policy: no-referrer`. The emailed link carries it in the URL fragment like verify/reset links and the API receives it only in the POST body (resolves SECURITY F-13; SEC-AUTH-12 asserts no token in any access or application log line and no GET route that accepts it) | FR-PRIV-2 (S) |
| EP-PRIV-06 | GET `/me/policy-acceptances` | verified | n/a | R-READ | own acceptance history: policy kind, version, content hash, `accepted_at`; supports the re-acceptance screen and NFR-PRIV evidence | FR-PRIV-3.2 |
| EP-PRIV-07 | POST `/me/password` | verified+reauth | token | R-AUTH | body `{new_password}` only (extra keys are `422`): instead of `current_password`, the session must hold a fresh re-auth proof (`POST /auth/reauth` with the password within the last 5 minutes, `REAUTH_WINDOW`), else `401 REAUTH_REQUIRED`; `204`, rotates session id (new cookie), revokes other sessions | FR-AUTH-3 |

## 5. Profile endpoints (Phase 1; policy `verified`, all object-scoped to caller)

| ID | Method and path | Notes | FR |
|---|---|---|---|
| EP-PROF-01 | GET `/me/profile` | profile, preferences, counts, completeness (`missing` list with impact on match accuracy; does not block use) | FR-PROF-2, FR-PROF-4 |
| EP-PROF-02 | PATCH `/me/profile` | partial update of preferences; null clears a field; salary requires currency+period together; bumps `profile_revision` | FR-PROF-2 |
| EP-PROF-03 | GET `/me/profile/{collection}` | collection in {skills, experiences, educations, projects, credentials, links}; full array | FR-PROF-1 |
| EP-PROF-04 | POST `/me/profile/{collection}` | create; `source` forced to `user_entered`; URL fields http/https only; per-collection caps | FR-PROF-1, FR-PROF-3 |
| EP-PROF-05 | PATCH `/me/profile/{collection}/{id}` | update; other user's id returns 404 | FR-PROF-1 |
| EP-PROF-06 | DELETE `/me/profile/{collection}/{id}` | `204`; 404 for others' ids | FR-PROF-1 |
Facts always report `source`; clients cannot set `source` to `confirmed_from_extraction` (Phase 2 confirm endpoint is the only writer, FR-PROF-5.1).

## 6. Jobs and matching endpoints (Phase 1; policy `verified`)

### 6.1 EP-JOB-01 `GET /jobs`
Query parameters (all optional): `q` (full-text, max 200 chars), `company`, `work_arrangement` (repeatable), `country` (ISO-3166 alpha-2, repeatable; matches restrictions or locations), `seniority`, `has_salary` (bool), `posted_within_days` (1 to 365), `source` (source key, repeatable), `state` in `all|saved|dismissed|hidden_dismissed` (default hides dismissed), `include_closed` (bool; include "may be closed"), `sort` in `posted_desc|fit_desc` (default `posted_desc`), `limit`, `cursor`.
Response item:
```json
{ "id": "...", "title": "...", "company": "...", "locations": [ ... ],
  "work_arrangement": "country_remote", "country_restrictions": ["KE"],
  "posted_at": "...", "fetched_at": "...", "freshness": "fresh|stale|may_be_closed",
  "source": { "key": "...", "name": "...", "attribution_text": "...", "last_success_at": "...", "stale": false },
  "canonical_url": "https://...", "salary": { ... } | null,
  "sponsorship_status": "available|unavailable|unknown|unstated",
  "state": { "saved": false, "dismissed": false },
  "fit": { "score": 71.5, "algo_version": "fit-1", "scored_components": 4, "unscored": ["salary"] } | null,
  "eligibility_summary": "eligible|ineligible|unknown" }
```
Rules: every item includes `source.attribution_text` and `canonical_url` (FR-SRC-6, FR-DISC-6); the UI says which destination an application would use (user-entered employer URL, licensed `apply_url`, or the listing `canonical_url`, D2); the response schema makes them non-nullable and a contract test fails otherwise. `fit_desc` ranks only the first 500 candidates after filters and the response sets `"sort_note": "fit ranking limited to top 500 matches of filters"` (ARCHITECTURE 12). Partial failure: if matching fails for some rows, those items return `fit: null, fit_error: "unavailable"` with HTTP 200 and `"partial": true` (FR-UX-2). Source outage: items stay, `source.stale` true (FR-SRC-4.1). Filtering uses bind parameters only (FR-DISC-4.4). FR: FR-DISC-1 to 4, 6; FR-SRC-6; FR-MATCH-1 to 4.

### 6.2 Other jobs endpoints
| ID | Method and path | Policy | Rate | Notes | FR |
|---|---|---|---|---|---|
| EP-JOB-02 | GET `/jobs/{id}` | verified | R-READ | full detail: sanitized description tree, all sources, arrangement with evidence, `fit` with components, `eligibility` per constraint with evidence, `freshness`, attribution, canonical URL, `apply_url` (nullable; null for Jobicy free tier), `sponsorship: {status, evidence_quote, evidence_url}` (status `unstated` for Jobicy; quote/url null unless status is available/unavailable). No logo or image URL is returned (none are stored); 404 if source disabled or tombstoned | FR-DISC-1, FR-SRC-6, FR-MATCH-1 to 4 |
| EP-JOB-03 | PUT `/jobs/{id}/state` | verified, CSRF | R-WRITE | body `{saved: bool, dismissed: bool}` (not both true); per-user; restore dismissed by setting false | FR-DISC-5 |
| EP-JOB-04 | POST `/jobs/{id}/reports` | verified, CSRF | R-WRITE | body `{reason, note?}`; one open report per user/job; goes to admin queue | FR-DISC-5.3 |
| EP-MATCH-01 | GET `/jobs/{id}/match` | verified | R-READ | same `fit` and `eligibility` objects as EP-JOB-02 for lightweight refresh; includes `algo_version` and the profile revision used; labelled "fit", never a probability | FR-MATCH-1 to 3 |
Eligibility object: `{ "constraints": [ {"name":"location","status":"unknown","evidence":[{"source":"description","quote":"...","span":[120,180]}], "note":"..." } ], "overall": "eligible|ineligible|unknown" }`. Constraint `status` is `eligible|ineligible|unknown|not_applicable`; `not_applicable` is used only for `sponsorship` when the profile says no sponsorship is needed (docs/MATCHING.md). `overall` is `eligible` only when every constraint is `eligible` or `not_applicable` and at least one is `eligible`; any missing input yields `unknown` (FR-MATCH-3.3). The `sponsorship` constraint is present from Phase 1: `unstated` and `unknown` both yield constraint status `unknown` when sponsorship is needed or unsure (never `eligible`, FR-MATCH-5, D3); evidence-backed `available`/`unavailable` enrichment arrives in Phase 2.

## 7. Admin and operations endpoints (Phase 1; policy `admin` for reads and `admin_reauth` for every write, all CSRF-protected for unsafe methods, all audited; routes disabled in staging/production until admin TOTP exists, section 2)

There are 11 admin endpoints: EP-ADM-01 to EP-ADM-10 in Phase 1 and EP-ADM-11 in Phase 5. Each write row below is `admin_reauth`; GET rows are `admin`.

| ID | Method and path | Notes | FR |
|---|---|---|---|
| EP-ADM-01 | GET `/admin/sources` | register entries with health: last success/error, consecutive failures, item counts, enabled | FR-ADM-1.1, FR-SRC-4.3, NFR-OPS-3 |
| EP-ADM-02 | GET `/admin/sources/{id}/runs` | recent runs (cursor) | NFR-OPS-3 |
| EP-ADM-03 | PUT `/admin/sources/{id}/enabled` | body `{enabled: bool, reason}`; enabling a source with an incomplete register entry returns `422` (DB constraint backstop); disabling hides jobs immediately | FR-SRC-1.2, FR-SRC-5.1 |
| EP-ADM-04 | PATCH `/admin/sources/{id}` | edit register fields (terms review date, limits, attribution, `allowed_hosts`, `listing_hosts`); audited with before/after hashes. Editing `allowed_hosts` or `listing_hosts` is two-step: the first call applies nothing and returns `202 {diff, confirm_token}` (stateless HMAC token bound to admin id, source id and the new list, valid 5 minutes); the second call repeats the body with `confirm_token` and applies it. Both calls are audited (`admin.source_hosts_change_requested`, `admin.source_hosts_changed`). Applying sets `enabled=false` and `owner_decision='pending'` until terms are re-reviewed | FR-SRC-1, SEC-ADM-02, SEC-ADM-04c |
| EP-ADM-05 | GET `/admin/reports` | open job reports (cursor), from the `admin_job_reports_v` view (no reporter identity) | FR-ADM-1.2, FR-DISC-5.3 |
| EP-ADM-06 | PATCH `/admin/reports/{id}` | `{status, resolution_note}` | FR-ADM-1.2 |
| EP-ADM-07 | POST `/admin/jobs/{id}/takedown` | `admin_job_takedown`: writes the tombstone; deletes the job when nothing references it, otherwise scrubs its content and hides it (`taken_down_at`), never deleting other users' rows (DATABASE_SCHEMA 5.4); audited `admin.job_taken_down` with the mode | FR-SRC-5.2 |
| EP-ADM-08 | GET `/admin/queue` | counts by status, dead-letter list (cursor) | NFR-REL-3.2 |
| EP-ADM-09 | POST `/admin/queue/{id}/retry` | requeue a dead job | NFR-REL-3.2 |
| EP-ADM-10 | GET `/admin/audit` | audit events by scope/action/time (cursor); `details` exposed as stored | FR-ADM-1.3 |
| EP-ADM-11 | POST `/admin/users/{id}/suspend` and `/deletion` | support actions; suspend revokes all of the user's sessions. Requires new `admin_owner` functions with an `admin_reauth` proof, designed in Phase 5; until then these are owner-CLI only (P1-T22A), because `user_set_status` and `session_revoke_all` are self-only (DATABASE_SCHEMA 3.6) | FR-ADM-2 (Phase 5) |
Admin endpoints return no profile, resume, draft or job-state data of users. Every endpoint has a non-admin negative test (FR-AUTH-7.2). There is no endpoint that sets a user's role or creates an admin (FR-AUTH-7.3, D8); admin accounts come only from the CLI allowlist. Test group SEC-ADM-04a..c (SECURITY test-ID table): every admin write without recent re-auth returns `401 REAUTH_REQUIRED`; with a stale `reauth_at` likewise; a non-admin gets `403`; routes are absent (404) when `ADMIN_API_ENABLED` is false; `allowed_hosts` change without a valid `confirm_token` applies nothing; every write yields an audit event.

| ID | Method and path | Policy | Notes | FR |
|---|---|---|---|---|
| EP-OPS-01 | GET `/healthz` | public | liveness, no dependencies, constant body | NFR-OPS-1 |
| EP-OPS-02 | GET `/readyz` | public (no detail) or internal | DB reachable and migrations at head; body has only `ok`/`not_ready`. Opt-in `READYZ_ALLOW_DB_AHEAD=true` (default false): a database revision unknown to the image (database ahead, after a rollback across a migration) is `ok` with a WARNING event `readyz.db_ahead`; empty or known-older databases stay `not_ready` | NFR-REL-5 |
Health endpoints are exempt from the CSRF/session rules and are listed in the route-policy test as `public`.

## 8. Cross-cutting API behaviors
- Verified gate and policy gate are applied by one dependency; the SPA shows the verification or re-acceptance screen on the corresponding error codes.
- `404` for cross-user ids on every user-owned route; tests assert identical responses for nonexistent and foreign ids.
- All unsafe operations that matter to security write an audit event (login success/failure, logout, password reset, role/status changes, source changes, takedowns, exports, deletion requests, approval events).
- Response bodies never contain `password_hash`, token hashes, session hashes or HMAC material.
- Noisy unauthenticated events (login failure, rate-limit rejection) go to the non-chained `auth_failure_events` table, not the audit chain (DATABASE_SCHEMA 6.2).
- Logging is structured with an allow-list of fields per event (no free-form message interpolation of request data); redaction by regex is not relied on (ARCHITECTURE 7.5).

## 9. Resume and AI endpoints (Phase 2, intent)
| ID | Endpoint | Policy | Notes | FR |
|---|---|---|---|---|
| EP-RES-01 | POST `/me/resumes` (multipart, size cap 5 MB default) | verified+consent | validates signature not extension; stores in private bucket; enqueues parse | FR-RES-1 |
| EP-RES-02 | GET `/me/resumes`, GET/DELETE `/me/resumes/{id}` | verified | versions; delete removes object, drafts, derived text | FR-RES-4 |
| EP-RES-03 | GET `/me/resumes/{id}/drafts` | verified | extracted items with state | FR-RES-3 |
| EP-RES-04 | POST `/me/resumes/{id}/drafts/{draft}/accept|reject` and PATCH to edit | verified, CSRF | only path that writes `confirmed_from_extraction` facts | FR-RES-3, FR-PROF-5 |
| EP-RES-05 | GET `/me/resumes/{id}/download-url` | verified | signed URL <= 5 minutes, owner only | FR-RES-1.3, NFR-SEC-9 |
| EP-AI-01 | GET `/me/ai/usage`, POST `/me/consents` | verified | quota view; consent record before first AI use | FR-AI-3, FR-AI-5.2 |
| EP-AI-02 | GET `/admin/ai/usage`, PUT `/admin/ai/kill-switch` | admin | cost report, global kill switch | FR-AI-3.4, NFR-OPS-4 |
Enrichment of eligibility (FR-MATCH-5 to 8) extends `eligibility` objects; no new endpoints beyond audit recompute `GET /jobs/{id}/match?recompute=audit` (admin or owner).

## 10. Applications endpoints (Phase 3, intent; policy `verified`)
| ID | Endpoint | Notes | FR |
|---|---|---|---|
| EP-APP-01 | POST `/applications` | create for a job (`status=saved` or `preparing`); one per user/job; the destination defaults to the job's listing `canonical_url` (`destination_source = listing_canonical_url`); response states `destination_source` and the punycode host (D2, M-13) | FR-APP-1 |
| EP-APP-02 | GET `/applications`, GET `/applications/{id}` | list (cursor), detail with history; `status` is the effective status (an expired or revoked approval shows `ready_for_review`, DATABASE_SCHEMA 8.1) | FR-APP-1 |
| EP-APP-03 | POST `/applications/{id}/transitions` | only non-gated target statuses: preparing, ready_for_review, interview, offer, rejected, withdrawn, archived, with `reason`; `approved`, `handed_off`, `applied_confirmed` as targets are rejected with `422` and never accepted here. When the current status is `handed_off` or `applied_confirmed`, the transition is performed by `gate_transition_out` and only the explicit allowed set is accepted (DATABASE_SCHEMA 8.1); others give `422` | FR-APP-1.2, FR-APP-1.3 |
| EP-APP-04 | POST `/applications/{id}/drafts` | start generation (async job; polling `GET /applications/{id}/drafts/{job}`); inputs confirmed facts + job text only | FR-APP-2 |
| EP-APP-05 | POST `/applications/{id}/versions` | save edit as new immutable version (the version is the single source of truth for the destination). Changing the destination is an explicit action: body field `destination: {source, url?}` with `source` one of `job_apply_url`, `user_entered_employer_url`, `listing_canonical_url` plus `confirm_destination_change: true`; a user-entered URL must be https, port 443 or none, no userinfo, no IP-literal host, and is stored with its host as a punycode A-label (`422 VALIDATION_ERROR` otherwise; the `safe_https_url` CHECK is the backstop); a `listing_canonical_url` or `job_apply_url` destination must equal the job's current URL and have its host in the source's `listing_hosts`, checked by the API and again by a database trigger (`422 DESTINATION_NOT_ALLOWED`, DATABASE_SCHEMA 8.1, N-4); `If-Match` on current `lock_version`; edits that change destination, documents, answers or version invalidate live approvals and return status to `ready_for_review` (response includes `approval_invalidated: true`) | FR-APP-4, FR-APR-5 |
| EP-APP-06 | GET `/applications/{id}/versions`, GET `/applications/{id}/versions/{n}`, GET `.../diff?from=&to=` | view and diff | FR-APP-4.2 |
| EP-APP-07 | POST `/applications/{id}/versions/{n}/restore` | creates a new version from an old one | FR-APP-4.2 |
| EP-APP-08 | GET `/applications/{id}/claims` | claim to fact mapping, unsupported flags | FR-APP-3 |
| EP-APP-09 | POST `/applications/{id}/claims/{claim}/acknowledge` | explicit acknowledgement of an unsupported claim | FR-APP-3.2 |
| EP-APP-10 | POST `/applications/{id}/confirm-applied` | verified+reauth, CSRF; only if status `handed_off`; calls the `gate_confirm_applied` database function (the only writer of `applied_confirmed`); requires explicit body `{confirm: true}` | FR-APP-5.2 |

## 11. Approval gate endpoints (Phase 3, intent; the gate is DATABASE_SCHEMA 8)
| ID | Method and path | Policy | Behavior | FR |
|---|---|---|---|---|
| EP-APR-01 | GET `/applications/{id}/approval-preview` | verified | returns, as plain text, the exact final content, attachment list with hashes, destination URL with its punycode host shown separately (and `destination_source`), version, TTL to be applied, unresolved unsupported claims, and `preview_hash` (hex). Server computes from stored rows | FR-APR-2.1, FR-APR-1 |
| EP-APR-02 | POST `/applications/{id}/approvals` | verified+reauth (mandatory, enforced again inside the database function), CSRF | body `{version_id, preview_hash, acknowledged_claim_ids[]}`. Server recomputes hash from stored data under a row lock; mismatch gives `422 APPROVAL_HASH_MISMATCH`; unresolved unsupported claims give `422 UNSUPPORTED_CLAIMS_UNRESOLVED`; application not in `ready_for_review` gives `409 CONFLICT`; success `201 {approval_id, expires_at}` (`expires_at` is computed by the database from its clock with the TTL clamped to 1 to 60 minutes, default 15; the request has no timestamp field); never accepts a client-supplied hash as authority | FR-APR-1, 2, 3, FR-APP-3.2 |
| EP-APR-03 | GET `/approvals` | verified | live approvals with time remaining; cursor | FR-APR-6.2 |
| EP-APR-04 | POST `/approvals/{id}/revoke` | verified, CSRF | revokes own live approval | FR-APR-6.1 |
| EP-APR-05 | POST `/approvals/{id}/handoff` | verified, CSRF | consume: recompute hash, then the database function checks bindings (current version, job, destination, status `approved`) and compare-and-sets, sets `handed_off`, returns `{destination_url}` (https only). Errors by outcome: `410 APPROVAL_EXPIRED`, `409 ALREADY_CONSUMED`, `409 APPROVAL_INVALIDATED` (revoked or invalidated), `422 APPROVAL_HASH_MISMATCH` (including binding mismatch), `404` for others' approvals (all audited as `approval.denied`). The SPA opens the employer page with `noopener,noreferrer` (`window.open(url, '_blank', 'noopener,noreferrer')` or an anchor with `rel="noopener noreferrer"`) | FR-APR-3 to 5, FR-APP-5.1 |
Requirements for these routes: no model, worker, import or API-key client path can reach EP-APR-02 or EP-APR-05; both require an interactive session with CSRF token and fail `403` for any request lacking it (FR-APR-2.3). There is no endpoint that creates an approval from a job, background task or import. Admin cannot create or consume approvals for a user. Approval writes are performed only by database functions that the API role may execute with a context proof that only the API process can mint; the API role cannot insert or update `approvals` rows or write gated statuses directly (DATABASE_SCHEMA 2.1, 2.5, 8). Responses never include the full serialized content hash input (to avoid duplicating personal content in logs); logs record hash prefix only.

## 12. Technology intelligence endpoints (Phase 4, intent; policy `verified`)
EP-TECH-01 `GET /tech/digest` (personalized, cursor); EP-TECH-02 `GET /tech/items/{id}` (facts section with source links, separately labelled analysis); EP-TECH-03 `GET/PUT /me/tech/topics` (user-declared topics only); admin source management reuses EP-ADM-01 to 04 with `kind=feed`. Maps to FR-TECH-1 to 6. Tables: DATABASE_SCHEMA 9.

## 13. Endpoint to requirement map (Phase 1 and gate)

| FR / NFR | Endpoint ids |
|---|---|
| FR-AUTH-1 | EP-AUTH-01, EP-META-01 |
| FR-AUTH-2 | EP-AUTH-02, EP-AUTH-03, verified policy on all `verified` routes |
| FR-AUTH-3 | EP-AUTH-04, 05, 06, 10, 11, EP-PRIV-07 |
| FR-AUTH-4 | EP-AUTH-07, EP-AUTH-08 |
| FR-AUTH-5 | section 1.3 (all unsafe routes) |
| FR-AUTH-6 | EP-AUTH-12 (reserved; users Phase 5; admin TOTP before admin API is enabled) |
| FR-AUTH-7 | admin policy on EP-ADM-*; no role-setting endpoint |
| FR-PROF-1 to 4 | EP-PROF-01 to 06 |
| FR-PROF-5 | EP-RES-04 |
| FR-RES-1 to 4 | EP-RES-01 to 05 |
| FR-SRC-1 | EP-ADM-03, EP-ADM-04 |
| FR-SRC-4, 5 | EP-ADM-01, 02, 03, 07 |
| FR-SRC-6, FR-DISC-6 | EP-JOB-01, EP-JOB-02 |
| FR-DISC-1 to 4 | EP-JOB-01, EP-JOB-02 |
| FR-DISC-5 | EP-JOB-03, EP-JOB-04, EP-ADM-05, 06 |
| FR-MATCH-1 to 4 | EP-JOB-01, EP-JOB-02, EP-MATCH-01 |
| FR-PRIV-1 | EP-PRIV-03 |
| FR-PRIV-2 | EP-PRIV-04, EP-PRIV-05, EP-AUTH-09 |
| FR-PRIV-3 | EP-PRIV-01, EP-PRIV-02, EP-PRIV-06, EP-PRIV-08, EP-AUTH-01 |
| FR-ADM-1 | EP-ADM-01 to 10 |
| FR-ADM-2 | EP-ADM-11 (Phase 5) |
| FR-APP-1 to 5 | EP-APP-01 to 10 |
| FR-APR-1 to 8 | EP-APR-01 to 05; audit via EP-ADM-10 |
| FR-UX-1 | EP-META-01 (feature hints) |
| FR-TECH-* | EP-TECH-01 to 03 |
| FR-AI-* | EP-AI-01, EP-AI-02 |
| NFR-SEC-1 | route-policy declaration (section 2) |
| NFR-SEC-6 | section 1.7 |
| NFR-OPS-1 | `X-Request-Id`, error format (1.5) |
| NFR-OPS-3 | EP-ADM-01, EP-ADM-02 |
| NFR-REL-3.2 | EP-ADM-08, EP-ADM-09 |
