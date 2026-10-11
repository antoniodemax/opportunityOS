# ADR 0010: Phase 1 job source is Jobicy (conditional enablement)

Date: 2026-10-11 · Status: Accepted (review date 2026-10-11; reviewers: independent fresh-context review agents; owner spot-check pending)
Serves: FR-SRC-1 to 7, FR-DISC-1 to 3, FR-MATCH-5, C-4, NFR-COST-1. Evidence: `docs/research/jobs-sources-evidence-2026-10-11.md`; dossier `docs/sources/jobicy.md`; log of the terms outcome in `docs/DECISIONS.md`.

## Context
Phase 1 needs one compliant, free source with a documented API. The evidence file records, verbatim, Jobicy's public API documentation: no account or authentication header is required; listings may be used in products without individual permission provided Jobicy is kept as the original source with the canonical Jobicy URL preserved; a new automated pass should start no more than once per hour; HTTP 429 is handled with deferred retry; `count` accepts 1 to 200 (default 200); cursors are valid for 24 hours; a status endpoint verifies up to 100 ids and a listing is closed only after an explicit closed result; the free feed returns listings from the last 7 days with a 3-hour delay; `jobDescription` is HTML to be sanitized. The free feed has no sponsorship field and no employer application URL (the original ATS URL is a paid Commercial API feature, $0.01 per job per key). The binding Terms of Service pages returned HTTP 403 to curl and WebFetch and were NOT read. The "signup-gating is a breach" concern recorded earlier belongs to Remotive, not Jobicy (REMEDIATION_PLAN D1).

## Decision
Jobicy is the Phase 1 source adapter (`adapter_key = 'jobicy'`), behind the source-independent adapter interface. Conditions:
1. Development and tests proceed now against recorded fixtures and a local fake server. ENABLING live ingestion (`sources.enabled = true`) and any public display require that the owner (or a person with browser access) has read Jobicy's binding Terms of Service and the outcome is recorded in `docs/DECISIONS.md`. The register's `owner_decision` stays `pending` and the DB CHECK prevents enabling until it is `approved` (DATABASE_SCHEMA 5.1). Reading the Terms is a gate on enabling, not on development. `scripts/verify_jobicy_terms.sh` records a dated snapshot hash and checks the quoted sentences and envelope.
2. Phase 1 never creates a Jobicy account, API key or Commercial API subscription (C-4, NFR-COST-1). Therefore `jobs.apply_url` is NULL for Jobicy; the application destination is a user-entered employer https URL or the listing `canonical_url`, and the UI says which (D2). `sponsorship_status` is always `unstated`, which maps to eligibility `unknown` (D3).
3. Attribution on every job view: source name and a clickable canonical Jobicy URL (FR-SRC-6). Application buttons never imply the listing is ours.
4. Rate behavior: at most one automated pass per hour; cursor pages followed sequentially; the 429 path defers with backoff, and the absence of a `Retry-After` header is handled by a default backoff (fixture labelled synthetic). Status synchronization via `/status` runs hourly or less often, batches of 100, for jobs unseen for 8 days or missing from 2 consecutive full passes; a job is marked closed only on an explicit closed result. Traversal per pass is capped.
5. Storage: raw description HTML is not kept, only a hash; sanitized tree stored; emails and phone numbers stripped from stored text; jobicy.com links in descriptions get `rel="nofollow noopener"`; no logo/image URLs are stored or rendered in Phase 1.
6. If the Terms outcome is negative, Phase 1 exit is evaluated with the adapter disabled and seeded fixtures only, and a superseding ADR chooses another source (candidates in INTEGRATIONS). Remotive is not an option for public display of third-party aggregation (its README forbids resubmission of its jobs to third-party sites).

## Consequences
- Phase 1 can complete LOCAL/CI evidence without touching Jobicy; STAGING evidence with live data is BLOCKED-ON-OWNER until condition 1 is satisfied.
- The free tier limits freshness to a 7-day window with a 3-hour delay and gives no employer URL; the product is honest about it (destination label, `unstated` sponsorship).
- Upgrading to the Commercial API later (a paid item, owner authorization required) would populate `apply_url` and requires no schema change.

## Alternatives rejected
- Remotive: its documentation restricts redistribution of its jobs to third-party sites.
- Scraping job boards: no documented permission, C-4 and legal exposure.
- Commercial Jobicy API in Phase 1: creates an account and a recurring cost without authorization.
