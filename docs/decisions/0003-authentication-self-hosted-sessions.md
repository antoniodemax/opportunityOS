# ADR 0003: Authentication and sessions (self-hosted cookie sessions vs managed provider)

Date: 2026-10-11 · Status: Accepted (review date 2026-10-11; reviewers: independent fresh-context review agents; owner spot-check pending). Session timeout defaults remain owner-adjustable proposals
Serves: FR-AUTH-1 to 5, 7, NFR-SEC-1, C-4, NFR-COST-1.

## Context
The PRD requires: no account enumeration, memory-hard password hashing, hashed single-use tokens with expiries, server-side logout/revocation, idle and absolute timeouts, session list/revoke later, CSRF defense, and no token in JS storage. The SPA and API are intended to be same-site. C-4 forbids sharing the owner's email with third parties or creating accounts without authorization, and Q-1 (budget) is unanswered.

## Research (fetched 2026-10-11)
- FastAPI's security docs describe OAuth2/OpenID concepts and helper schemes (apiKey in cookie/header, http, oauth2); they do not provide a built-in cookie-session mechanism. The JWT tutorial recommends `pwdlib` with Argon2, warns JWTs are signed not encrypted, and shows verifying a dummy hash for unknown users to avoid timing-based enumeration.
- OWASP Session Management: at least 64 bits of CSPRNG entropy (128 for custom ids), optional storage of a hash of the token, `Secure`, `HttpOnly`, `SameSite` (Strict preferred, Lax acceptable), `__Host-` prefix recommended for session ids, server-enforced idle and absolute timeouts, new session id on privilege change, server-side invalidation on logout.
- OWASP CSRF: use the framework's mechanism if present; otherwise signed double-submit tokens bound to the session, Origin/Fetch-Metadata checks, custom headers, and SameSite only as defense in depth.
- OWASP Password Storage: Argon2id minimums such as 19 MiB memory, 2 iterations, parallelism 1.
Managed identity providers were not evaluated from their documentation in this draft; the comparison below rests on PRD constraints, not on provider facts.

## Decision
Self-hosted server-side sessions in the `identity` module:
- Opaque 32-byte random token in cookie `__Host-session` (`HttpOnly; Secure; SameSite=Lax; Path=/`), SHA-256 stored in `sessions`.
- Argon2id through `pwdlib`, parameters at or above the OWASP minimum and benchmarked on the host, stored with the hash for rehash-on-login.
- CSRF: Origin/Fetch-Metadata check plus HMAC token bound to the session in `X-CSRF-Token` (ARCHITECTURE 7.2).
- Idle 30 min sliding and absolute 8 h as configurable proposals; re-auth (password re-entry within 5 minutes) is mandatory for account deletion, data export, password change, approval creation, `confirm-applied` and every admin write. All sessions are revoked on password change/reset, email verification, suspension and deletion request.
- Pre-auth lookups (session by token hash, user by email, token verification) and every identity write (registration, session create/touch/re-auth/revoke, token issue, verify, reset, password change, deletion request) run through narrow SECURITY DEFINER functions; the write functions and the password-hash lookup also verify a context proof minted by the API process (DATABASE_SCHEMA 2.5, 3.6); the API role cannot read `password_hash` or token-hash columns, cannot insert or update `sessions`/`one_time_tokens` or insert `users`, and `users.role`, `email_verified_at` and `status` cannot be changed by the API role (column grants plus trigger; DATABASE_SCHEMA 2.1, 3.1, 3.6).
- Email verification and reset links carry the token in the URL fragment, not the path or query.
- Argon2 work is bounded by a global semaphore (2 to 4) off the event loop; the dummy hash uses the same parameters.
- Registration is invite-only (or owner-only) until NFR-PRIV-4 passes; admin accounts exist only through a CLI allowlist, and the admin API is disabled in staging and production until admin TOTP exists (D8).
- Rate limiting keys on the submitted normalized email whether or not the account exists, trusts a forwarded IP only with a shared-secret header, aggregates IPv6 to /64 and keys limiter buckets with an HMAC pepper (API_SPEC 1.7).
- Email verification and password reset through hashed one-time tokens and a transactional email adapter (worker only).
- MFA (TOTP) in Phase 5 inside the same module.
- No JWT.

## Consequences
- We own the correctness of credential handling, reset flows, rate limiting and enumeration resistance; each is covered by named tests (Phase 1 exit criteria 3 to 4).
- One indexed DB lookup per authenticated request; acceptable at beta scale.
- Same-site deployment is mandatory: staging uses the SPA host rewrite to the API (ARCHITECTURE 7.8, ADR 0007).
- No dependence on a vendor roadmap, pricing or data residency for identity; no user email leaves the system except to the email provider.
- Reversal path: the `identity` module is the only issuer of `RequestContext`. A managed provider could replace login and verification while keeping the sessions table or mapping external subject ids to `users`.

## Alternatives rejected
- Managed identity provider (hosted login, SDK sessions): faster to start and offloads MFA, but adds a recurring cost or free-tier cap not yet authorized (Q-1), shares user emails with a third party before authorization (C-4), splits user identity across systems that must be kept in sync for tenant rules and deletion (FR-PRIV-2), and makes PRD-level test control over enumeration and token handling harder. Revisit if Phase 5 effort for MFA/recovery proves disproportionate; record a superseding ADR.
- JWT bearer in header or cookie: not needed (no cross-service verification), complicates revocation and logout invalidation.
- `SameSite=None` cross-site cookie deployment: weakens CSRF posture.
