# Source card: Jobicy public Jobs API

Register entry (FR-SRC-1) for `sources.key = 'jobicy'`. Phase 1 adapter (ADR 0010, INTEGRATIONS.md A and B1). Evidence: `docs/research/jobs-sources-evidence-2026-10-11.md` and `docs/research/jobicy-terms-snapshot-2026-10-11.md` (verbatim quotes with section names, digest). Re-check script: `scripts/verify_jobicy_terms.sh`.

Status: REGISTER ENTRY COMPLETE EXCEPT THE OWNER FIELDS. The source is seeded `enabled=false`, `owner_decision='pending'`, `terms_reviewed_on` NULL-equivalent (see below). The DB CHECK keeps it disabled until the owner records D-001 in `docs/DECISIONS.md` and fills the fields marked OWNER here. Development, tests and CI use fixtures only and never need this field.

## Fields

| Field | Value |
|---|---|
| key / adapter_key | `jobicy` / `jobicy` |
| name / attribution_text | "Jobicy" / "Jobs provided by Jobicy" with a link to the job's canonical Jobicy URL on every job view (FR-SRC-6) |
| access_method | Public JSON API `GET https://jobicy.com/api/v2/remote-jobs` (cursor pagination, `count` 1-200, default 200) and batch status `GET https://jobicy.com/api/v2/remote-jobs/status?ids=` (up to 100 ids). GET only. No account, no API key, no Bearer header. Phase 1 never creates a Jobicy account or key (D1, FR-SRC-1.2a) |
| allowed_hosts | `jobicy.com` |
| terms_url | Developer page https://jobicy.com/jobs-rss-feed (read 2026-10-11, "Updated October 1, 2026"). Binding Terms of Service https://jobicy.com/terms-of-use: HTTP 403 to curl and WebFetch, NOT READ |
| terms_reviewed_on | OWNER: blank until D-001 is closed. Do not fill it from the developer page alone |
| legal_basis | Proposed `permitted` (developer page: "You may use Jobicy listings in your own products and user experiences without requesting individual permission."). Not final until the binding ToS is read |
| owner_decision | `pending` (D-001 OPEN). Owner action: read the ToS in a browser, record outcome and date in DECISIONS.md, then set `approved` or `rejected` |
| Hard condition | Reading the ToS is a hard condition for ENABLING live ingestion and for ANY public display of jobs. It is not a condition for development against fixtures (D1). If the ToS conflicts with the developer page, stop and escalate |
| Commercial use | Developer page permits normal product integrations without a separate agreement ("No approval required for normal integrations"); contact only for high-volume commercial partnerships |
| Attribution | Keep Jobicy as source; preserve the canonical Jobicy job URL; do not present listings as ours or remove attribution. API envelope notice also asks that application buttons go to the URL in the feed. Our rule: link text and "Jobs provided by Jobicy" next to every listing; links `rel="noopener noreferrer nofollow"`, `target="_blank"` |
| Affiliate parameter | The page offers an optional `?u=` referral parameter. We do NOT append it (no account, canonical URL stays unmodified). Owner may revisit |
| Storage rule | Developer page: "Store only what your interface needs and retain the Jobicy listing URL." Our rule: `storage_rule = 'full'` for sanitized description text, title, company, excerpt, geo string, salary fields, Jobicy URL, pub date; the RAW description HTML is NOT stored, only its hash (`raw_hash`); NO company logo URLs stored or rendered in Phase 1 (D10); emails and phone numbers are stripped from stored job text (U-10 default, SECURITY.md) |
| retention_days | Proposed: keep a job while in the 7-day window plus lifecycle states below; hard delete or tombstone rules per FR-SRC-5. Final number is an owner/legal item (U-4) |
| Rate limits | No numeric limit published. Page: "Start a new automated pass no more than once per hour; follow its cursor pages sequentially". Our register: `rate_limit_per_hour = 1`, `min_interval_seconds = 3600`, default schedule every 6 hours (a few passes per day). Traversal per pass is capped (page cap set in T16; D12). Status checks hourly or less. HTTP 429: deferred retry honoring `Retry-After` when present, exponential backoff with jitter when absent |
| Geography | Global remote jobs, skewed to USA/Europe in a 200-job sample on 2026-10-11 (USA 75, UK 11, Europe 7, Brazil 6, APAC 6). No Africa/Kenya slug (`geo=africa` returned 400). `jobGeo` is a free-text string; remote scope classification is heuristic and stores the source string as evidence |
| Window | Feed holds jobs published in the last 7 days with a 3-hour delay. Absence from the feed does NOT mean closed |
| Fields used | id, url, jobTitle, companyName, jobIndustry[], jobType[], jobGeo, jobLevel, jobExcerpt, jobDescription (HTML), pubDate, salaryMin/Max/Currency/Period. `companyLogo` is ignored |
| apply_url | NULL for the free API (`url` is the Jobicy listing). Application destination defaults to the listing `canonical_url`; a user-entered employer URL (https only, validated, punycode host shown, bound into the approval hash) replaces it only by explicit user action; the UI says which (D2, M-13; ToS questions in DECISIONS D-001) |
| sponsorship | Always `unstated` (no field in the feed). Maps to eligibility constraint `unknown`, never eligible (D3) |
| Failure behavior | 400 (expired/modified cursor or bad slug): restart traversal once per pass; 405 non-GET: bug; 429: deferred retry; 5xx/timeouts: backoff, run marked failed, existing jobs untouched, source health `degraded`. Schema drift: reject the row, count it, never mark closed by absence |
| Lifecycle (D12) | Call `/status` (batches of 100, at most hourly) for jobs unseen for >= 8 days OR missing from 2 consecutive successful full passes. `closed` -> inactive; `unknown` -> unchanged and labelled "not confirmed"; never shown as "closed" on absence alone. Status responses may be cached 60 s by Jobicy ("Public responses can be cached for 60 seconds.") |
| HTML handling | `jobDescription` is HTML: "Treat jobDescription as HTML and sanitize it". Server-side allowlist sanitizer (T16): links to jobicy.com and others get `rel="noopener noreferrer nofollow"`; scripts/styles/iframes/`javascript:`/`data:` removed; URLs in descriptions are never fetched server-side |
| Kill switch | `sources.enabled=false` hides jobs on the next query and stops scheduling (FR-SRC-5.1) |
| Takedown | Tombstone by `(source_id, source_job_id)` (FR-SRC-5.2) |
| Contact in User-Agent | None in Phase 1 (owner email not shared with third parties; B-06). UA string identifies the project only |
| Verdict | Use now for development (fixtures). Live enabling: BLOCKED-ON-OWNER (D-001) |

## Open items (owner)
1. D-001: read https://jobicy.com/terms-of-use in a browser; record the outcome and date in `docs/DECISIONS.md`; fill `terms_reviewed_on` and `owner_decision`.
2. Confirm Phase 1 links users to Jobicy listing pages or to a user-entered employer URL (D2) rather than buying a Commercial key.
3. B-06: decide whether any contact string appears in the outbound User-Agent.
4. After any change on the developer page (the script digest changes), re-read and update this card.

## Implementation notes (filled by T16)
DB-free part, 2026-10-12. Code: `backend/app/sources/jobicy/` (adapter, `geo.py`), shared `backend/app/sources/{adapter,safe_http,sanitize}.py`. Tests: `backend/tests/unit/sources/`.
- Fixtures `backend/tests/fixtures/jobicy/synthetic_*.json` are HAND-AUTHORED (SYNTHETIC), built 2026-10-12 from the documented field list; no live call was made (B-03 not granted). Each file carries a `provenance` string. Live-shape verification is outstanding.
- ASSUMED until a live response is seen: cursor query parameter `cursor`, envelope field `nextCursor`, `/status` response shape `{"jobs": [{"id", "status"}]}`, `pubDate` as ISO 8601 (naive read as UTC), 400 error body shape. Retry-After format NOT observed (both seconds and HTTP date are parsed).
- Pass limits: `count=200`, at most 25 pages per pass (then `partial`), min 3600 s between passes (`rate_limited` without any request), one traversal restart on a continuation 400, 429 -> `deferred` (Retry-After capped at 24 h; without it, backoff 300 s x 2^n with full jitter, capped at 6 h; no in-pass retry).
- `work_arrangement` uses the DATABASE_SCHEMA 5.3 vocabulary. Region strings (Europe, EMEA, APAC, LATAM) map to `unknown` with evidence rule `region`, because 5.3 has no region value.
