# ADR 0007: Deployment topology and hosting constraints

Date: 2026-10-11 · Status: Proposed (stays Proposed; blocks only staging, not local/CI work. Provider selection blocked on owner answer Q-1 and provider research)
Serves: C-1, C-4, NFR-COST-1, NFR-REL-4, NFR-REL-5, NFR-SEC-4, NFR-QA-4.

## Context
BRIEF fixes the direction: Vercel frontend, managed backend/worker host, managed Postgres, private object storage, Docker Compose locally. No paid resource may be created without authorization. Cookie sessions require SPA and API to be same-site.

## Research (fetched 2026-10-11)
Vercel's project configuration page lists `headers` and `rewrites` (including routing to external URLs) in `vercel.json`. Details of rewrite proxying (timeouts, cookie and header pass-through, client-IP forwarding) and any backend or database provider's free-tier terms were not fetched and are unverified.

## Decision
- Topology as in ARCHITECTURE 3 and 9: static SPA on Vercel; one container image for API and worker on a managed container host; managed Postgres; private S3-compatible bucket from Phase 2; Docker Compose for local and CI.
- Same-origin by default: the SPA calls `/api/v1`; on staging Vercel rewrites `/api/*` to the backend; locally the Vite dev server proxies the same path. Production prefers `app.<domain>` and `api.<domain>` (same site) with explicit CORS allowlist and credentials.
- Provider-neutral selection criteria for backend host and Postgres: free/low tier without a card for staging, native or attachable Postgres with TLS and backups, ability to run a second process or scheduled one-shot (`worker --once`), release/migration command, secret store, image-tag rollback, region choice.
- Three login DB roles (`migrator`, `api`, `worker`) plus NOLOGIN definer-owner roles (ADR 0006); the migrator credential exists only in the release step and the owner CLI, never in the API or worker environment.
- Rollback = redeploy previous image tag against an expand/contract-compatible schema.
- Milestone M1.1 includes a spike to prove: cookie attributes survive the rewrite, request timeout is adequate, the proxy can attach a shared-secret header that the API verifies before trusting the forwarded client IP (otherwise per-IP limits are off and only per-account and per-normalized-email limits apply, stated openly), CSP works with the React build's inline styles without wildcard Vercel origins, RLS `set_config('app.user_id', ..., true)` works with the host's pooling.

## Consequences
- No resource is created by this ADR. Staging needs a list of paid items with monthly estimates and owner authorization before provisioning.
- If the spike shows the rewrite is unsuitable, staging falls back to a custom domain pair (requires owner authorization for a domain) or to hosting the SPA with the API on the same platform; this ADR will be superseded.
- Free tiers may sleep or lack a persistent worker; `worker --once` on a schedule keeps the design runnable there, at the cost of ingestion latency and email delay.

## Alternatives rejected
- Cross-site SPA and API with `SameSite=None`: weaker CSRF posture, third-party cookie blocking risk.
- Everything on one platform (SPA served by the API): simpler but diverges from the BRIEF's stated direction; kept as a fallback.
- Kubernetes or multi-service orchestration: C-2.
