# ADR 0004: Tenant isolation (repository scoping vs row-level security)

Date: 2026-10-11 · Status: Accepted (review date 2026-10-11; reviewers: independent fresh-context review agents; owner spot-check pending)
Serves: NFR-SEC-1, NFR-SEC-2, FR-PROF-1.3, FR-DISC-5.1, R-3.

## Context
Every user-owned table must be reachable only through the owner's id. A single missed `WHERE user_id` is the highest-probability cross-tenant leak for a solo developer.

## Decision
Two layers, one primary:
1. Primary: every repository function on a user-owned table requires a `TenantScope` (obtained only from the request context) and applies the owner filter. A CI lint test fails when a repository function touching a user-owned model lacks a scope parameter. Cross-user ids return 404.
2. Backstop: PostgreSQL row-level security with `FORCE ROW LEVEL SECURITY` on all user-owned (class U/C) tables, policy on `user_id = current_setting('app.user_id')`, set per transaction with `SELECT set_config('app.user_id', :uid, true)` (bind parameter; never interpolated `SET LOCAL`; session-level `SET` forbidden; every query in an explicit transaction); unset matches nothing. `users` is in the tenant table registry. Pre-auth lookups use narrow definer functions because RLS has no user context yet. API and worker roles do not own tables.
3. A generated cross-user test matrix over the model registry runs read/update/delete as user B against user A's rows for every user-owned resource, in CI, with RLS enabled and with it disabled (to prove the application layer alone also holds).

## Consequences
- Defense in depth: a missing filter is caught by RLS and by tests.
- Extra per-transaction statement and policy overhead (measure with the NFR-PERF-1 load test).
- Needs confirmation (M1.1 spike) that transaction-local settings behave correctly with the managed host's connection pooling; `set_config(..., true)` is transaction-scoped, which is the intended safe mode. Tests cover mid-request commit and rollback not leaking the setting to the next request on a pooled connection. Not verified from documentation in this draft.
- Admin queries on global tables are unaffected; admin has no route to user-owned content.
- Limit (second security review, H-1): RLS keyed on `app.user_id` protects against application bugs only. Any session of the API or worker role can `set_config('app.user_id', <any user>, true)`, so an attacker with SQL access to those roles can read and modify ordinary user-owned rows of any user. Writes that matter (identity, sessions, tokens, status, approvals, audit) go through definer functions that verify a context proof (DATABASE_SCHEMA 2.5); the remaining read/write residual is PROPOSED owner decision D-013 with launch blocker B5-13. Views over user-owned tables are `security_invoker` so they do not bypass RLS as the owner.

## Alternatives rejected
- RLS only: hides authorization logic in SQL, harder to unit test and debug solo.
- Repository scoping only: single layer of defense.
- Schema- or database-per-tenant: migration and connection overhead disproportionate for hundreds of users.
