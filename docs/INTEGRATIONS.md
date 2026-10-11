# Integrations: source register

Owner: jobs-integrations-engineer. Evidence fetched 2026-10-11 (all dates below are that date unless stated). Raw excerpts: `docs/research/jobs-sources-evidence-2026-10-11.md` and `docs/research/tech-feeds-evidence-2026-10-11.md`. The previous local-first version is in `docs/legacy-local-first/INTEGRATIONS.md` (its Anthropic pricing and BrighterMonday/Fuzu notes are not carried over; they are outside this register).

Remediation applied 2026-10-11 (docs/REMEDIATION_PLAN.md D1, D2, D3, D10, D12). Jobicy source card: `docs/sources/jobicy.md`; owner decisions: `docs/DECISIONS.md`; re-check script `scripts/verify_jobicy_terms.sh`; verbatim quotes with section names: `docs/research/jobicy-terms-snapshot-2026-10-11.md`.

Principles: public does not mean licensed. Only an API/feed whose published terms permit our use is a candidate. No scraping, no ATS submission endpoints. "UNVERIFIED" marks anything I could not read; it blocks launch use until a human reads it. This is not legal advice; a commercial launch needs a counsel/owner read of each binding Terms of Service.

Context: public multi-user SaaS, users worldwide with Kenya/Africa relevance, we store jobs in our own Postgres, show them with attribution, link out to the employer/source page, and never auto-apply.

## A. Phase 1 recommendation

**Jobicy public Jobs API (`https://jobicy.com/api/v2/remote-jobs`) is the one Phase 1 job adapter.**

Why:
- It is the only source read whose published developer terms expressly allow our use: "You may use Jobicy listings in your own products and user experiences without requesting individual permission ... create your own interfaces, summaries, categories, search experiences" and "No approval required for normal integrations" (job boards, career tools, AI assistants named).
- No key, no account, JSON, cursor pagination, 200 per page, a batch status endpoint (`/status?ids=`, 100 IDs) that lets us expire stored jobs on explicit `closed`, structured salary, and a `jobGeo` field for remote scope.
- Obligations are small and implementable: credit Jobicy, keep the canonical Jobicy job URL, do not claim listings as ours, sync at most hourly, handle 429 and 400-on-bad-cursor.

Conditions (D1). The "signup-gating is a breach" clause (Remotive, B2) is NOT Jobicy's and does not apply to this choice. Reading Jobicy's binding terms is a HARD CONDITION for ENABLING live ingestion and for ANY public display of jobs; it is NOT a condition for development against fixtures. Phase 1 never creates a Jobicy account or API key.
1. Jobicy's binding Terms of Service (`/terms-of-use`) returned HTTP 403 to curl and WebFetch and were NOT read (re-confirmed by `scripts/verify_jobicy_terms.sh`, check 9). The owner must read them in a browser and record the result and date in `docs/DECISIONS.md` (D-001). If they conflict with the API page, stop and escalate.
2. Default (free) `url` is the Jobicy listing, not the employer ATS link. The envelope notice asks that application buttons redirect to the URL provided in the feed unless the paid Commercial key ($0.01 per job with a direct link, once per key) is used. Therefore `jobs.apply_url` is NULL for Jobicy (D2). The application destination is the user-entered employer URL (https only, validated, bound into the approval hash from `application_versions`) OR the listing `canonical_url`; the UI says which. This fits the product rule "handoff to employer's page, user confirms status".
3. Honest limits to show in the UI: feed covers the last 7 days only, 3-hour delay; geography is skewed to USA/Europe (sample of 200: USA 75, UK 11, Europe 7, Brazil 6, APAC 6); no Africa slug (`geo=africa` returned HTTP 400); `jobGeo` is a free-text string, so remote scope classification is heuristic; no sponsorship field, so `sponsorship_status` is always `unstated` from this source (D3); `unstated` and `unknown` both map to eligibility constraint `unknown`, never eligible.

Runner-up: Remotive (see register). Its rules are workable but volume is tiny (18 active listings on 2026-10-11), data is delayed 24 h and there is a "do not submit to third-party sites" clause.

## B. Job source register

Verdicts: **Use now** = build in Phase 1; **Later** = permitted or probable but needs verification, owner action, or fits a later phase; **Avoid** = terms or technical access block use.

### B1. Jobicy
| Item | Detail |
|---|---|
| Doc | https://jobicy.com/jobs-rss-feed (fetched; "Updated October 1, 2026") |
| Terms | Developer "Fair use" section on same page (read). Site Terms of Service https://jobicy.com/terms-of-use: 403, NOT read |
| Commercial use | Permitted without individual permission for products incl. job boards, career tools, AI assistants (verbatim: "No approval required for normal integrations"). Contact only for high-volume commercial partnerships |
| Attribution | Keep Jobicy as source, preserve canonical Jobicy job URL, do not present listings as your own or remove attribution; API notice: "clearly credited with a direct link to the source, and all application buttons redirect to the original job URL provided in this feed". Footer: "Use of content requires a clickable source link." |
| Storage | Verbatim (Overview, step "Read the jobs array"): "Store only what your interface needs and retain the Jobicy listing URL." and (Fair use) "cache responses where appropriate". Cursor valid 24 h. Our rule: sanitized description text and metadata stored; raw description HTML NOT stored (SHA-256 only); no company logos stored or rendered in Phase 1 |
| Redistribution | Not addressed beyond products and "newsletters"; no bulk resale clause read. Do not build "misleading job databases" or spam networks |
| Rate limits | Numeric limit not published. Verbatim: "Start a new automated pass no more than once per hour; follow its cursor pages sequentially to complete that pass."; "Handle HTTP 429 with deferred retry."; status checks "hourly or less often" in groups of 100; "Public responses can be cached for 60 seconds." (status); `count` 1-200, default 200. Our register: 1 pass/hour maximum, default every 6 h, traversal capped per pass |
| Auth | None (public). Optional Bearer key for Commercial API (direct ATS URL, wallet billing) |
| Geography | Global remote; locations via `?get=locations`; sample skewed US/Europe; Kenya/Africa not a slug |
| Fields | id, url, jobTitle, companyName, companyLogo, jobIndustry[], jobType[], jobGeo, jobLevel, jobExcerpt, jobDescription (HTML), pubDate, salaryMin/Max/Currency/Period. Remote scope: `jobGeo` string (e.g. "Anywhere", "USA", "Canada, USA"). Sponsorship: none (always `unstated`) |
| Failure behavior | 400 for expired/modified cursor or bad slug (restart traversal once); 405 non-GET; 429 rate limit (header format not observed; backoff also without Retry-After); status endpoint: active/closed/unknown (unknown is not closed). Absence from the 7-day feed does not mean closed |
| Verdict | **Use now** for development (fixtures); live enabling and public display BLOCKED-ON-OWNER until the ToS is read (D-001) |
| Reason | Explicit product-use permission, no key, status endpoint |

### B2. Remotive
| Item | Detail |
|---|---|
| Doc/terms | https://github.com/remotive-com/remote-jobs-api (README) and https://remotive.com/api-documentation (fetched); live API legal notice read |
| Commercial use | Access granted "so that developers can share our jobs further"; paid private API from a $5k/mo budget (per live notice). Displaying jobs "to collect signups/email addresses" is a breach (REMOTIVE's clause only; not Jobicy's, D1), which would affect any gated-signup product design if Remotive is added |
| Attribution | Link to the Remotive URL AND name Remotive as source, or access is terminated |
| Redistribution | "Do not submit Remotive jobs to third Party websites, including ... Jooble, Neuvoo, Google Jobs, LinkedIn Jobs" |
| Storage | Not stated. Jobs are delayed 24 h |
| Rate limits | Advised max 4 fetches/day; over 2/min blocked |
| Auth | None |
| Geography | Global remote; `candidate_required_location` free text |
| Fields | id, url, title, company_name, company_logo, category, tags, job_type, publication_date, candidate_required_location, salary (free text), description (HTML). No sponsorship |
| Failure | Not documented; "excessive requests will be blocked" |
| Verdict | **Later** (secondary source) |
| Reason | Terms acceptable but 18 active listings on 2026-10-11 and the signup-wall clause needs a product decision |

### B3. Remote OK
| Item | Detail |
|---|---|
| Doc/terms | https://remoteok.com/api (API legal notice read), https://remoteok.com/legal (read) |
| Commercial use | Not stated either way |
| Attribution | Followable (no nofollow) link back to the Remote OK URL and name Remote OK, or API access suspended. Logo is a registered trademark, do not use without written permission |
| Storage/redistribution | No rule found in either page |
| Rate limits, auth | Not stated; no auth |
| Geography | Global remote; `location` often empty |
| Fields | id, slug, epoch/date, company, position, tags, description (HTML), location, apply_url, salary_min/max (0 if absent), url. No sponsorship |
| Failure | Not documented |
| Verdict | **Later** |
| Reason | Silence on commercial reuse/storage; sparse location data; needs owner or written clarification |

### B4. We Work Remotely
| Item | Detail |
|---|---|
| Doc/terms | RSS (https://weworkremotely.com/remote-jobs.rss, HTTP 200, ttl 60). Terms and feed-info page returned 403: NOT read. robots.txt allows `/` |
| Everything else | Commercial use, attribution, storage, rate limits: UNVERIFIED |
| Fields | title, region, country, state, skills, category, type, description (HTML), guid |
| Verdict | **Avoid** until terms are read |
| Reason | A reachable feed is not a licence; no terms read |

### B5. Arbeitnow
| Item | Detail |
|---|---|
| Doc/terms | https://www.arbeitnow.com/blog/job-board-api; https://www.arbeitnow.com/terms (both read); UK host https://www.arbeitnow.co.uk/api/job-board-api |
| Commercial use | API call-out: "This is a free public API ... please do not abuse"; ToS s.11: link back required, "We may revoke the permission to use API at any time". ToS licence clause bars commercial use or public display of "the materials" (applicability to API data is ambiguous). Paid private endpoint offered |
| Attribution | Link back to Arbeitnow |
| Rate limits | Not published; data refreshed hourly, 325 per page, `?page=` |
| Auth | None |
| Geography | Germany/Europe, UK host |
| Fields | slug, company_name, title, description, remote (bool), url, tags, job_types, location, created_at. Sponsorship: `visa_sponsorship=true|false` filter parameter (documented), not a returned field |
| Failure | Not documented |
| Verdict | **Later** |
| Reason | Valuable sponsorship filter but Europe-focused and ToS ambiguity on commercial use; ask the operator in writing |

### B6. Adzuna
| Item | Detail |
|---|---|
| Doc/terms | https://developer.adzuna.com/overview, https://developer.adzuna.com/docs/terms_of_service, /docs/search (read) |
| Commercial use | Permitted use: publishing Adzuna ad listings, salary estimates, personal research. Other commercial use only for a 14-day trial, then possible licence agreement |
| Attribution | Label each displayed ad "Adzuna" (min 116x23 px), hyperlinked to Adzuna |
| Storage | On termination remove all data acquired. No explicit retention rule otherwise |
| Redistribution | "Direct all queries via Adzuna"; do not contact listing providers; do not extract for commercial reuse; one account per entity |
| Rate limits | 25/min, 250/day, 1000/week, 2500/month by default; higher by request |
| Auth | app_id + app_key |
| Geography | Per-country endpoints (`/jobs/{country}/search/{page}`). Country list not on fetched pages; Kenya UNVERIFIED |
| Fields | Search endpoint plus salary/histogram/regional data; the full field list was not read (interactive docs not fetched). Remote scope and sponsorship: UNVERIFIED |
| Failure | Not read |
| Verdict | **Later** |
| Reason | Publishing listings is allowed, but quotas (2,500/month) are tight for multi-user use and the country list and field set are unverified |

### B7. Greenhouse Job Board API
| Item | Detail |
|---|---|
| Doc | https://developers.greenhouse.io/job-board.html (read) |
| Terms | No reuse/licence/attribution terms on that page; Greenhouse developer terms NOT read. Postings belong to each employer |
| Auth | GET endpoints public ("authentication is not required for any GET endpoints"). The POST application endpoint needs Basic Auth: never used |
| Rate limits | Not stated on page |
| Geography | Per employer board token (`boards-api.greenhouse.io/v1/boards/{token}/jobs`) |
| Fields | title, location, content (with `?content=true`), departments/offices, pay_input_ranges (with `pay_transparency=true`). Remote/sponsorship: only via free text |
| Verdict | **Later** |
| Reason | Technically easy, but no licence for third-party aggregation was found; use only for a curated list of employers after terms or written permission. Never an application path |

### B8. Lever Postings API
| Item | Detail |
|---|---|
| Doc | https://github.com/lever/postings-api (README, read) |
| Terms | No third-party reuse terms read. README intent: customers' own job sites |
| Auth/limits | GET public for `published` postings. Stated limit only on application POST (2/s -> 429); never used |
| Geography | Per company site slug; global (api.lever.co) and EU (api.eu.lever.co) |
| Fields | text, categories, workplaceType (unspecified/on-site/remote/hybrid), salaryRange, hostedUrl, applyUrl |
| Verdict | **Later** (same condition as Greenhouse) |
| Reason | Best structured remote field of any source read (`workplaceType`), but licence for aggregators unproven |

### B9. Ashby Job Postings API
| Item | Detail |
|---|---|
| Doc | https://developers.ashbyhq.com/docs/public-job-posting-api (read) |
| Terms | "get data for all currently published Job Postings for your organization. If you host your own careers page, you can use this data": for the owner's own org. No third-party licence read; a "Dedicated Partner Job Feeds" page exists, not read |
| Fields | isListed, isRemote, workplaceType, descriptionHtml/Plain, publishedAt, compensation. No sponsorship |
| Verdict | **Avoid** for aggregation until Ashby confirms or a partner feed is agreed |

### B10. ReliefWeb
| Item | Detail |
|---|---|
| Doc | https://apidoc.reliefweb.int/ (read) |
| Terms | API page terms (read): job data "contributed by information partners and may contain copyrighted material owned by the original source. You should respect the intellectual property rights of the original source". Site terms page https://reliefweb.int/terms-conditions: NOT read (202 empty / 403). Site footer says content is CC BY 4.0 "except where otherwise noted" |
| Commercial use | Not stated; no fees |
| Attribution | Not specified in API text; cite ReliefWeb and the original organisation |
| Auth | `appname` required; from 1 Nov 2025 must be pre-approved (owner must request one) |
| Rate limits | 1,000 entries per call, 1,000 calls per day |
| Geography | Global humanitarian/NGO jobs, training |
| Fields | Not extracted; country/theme filters in docs (not verified here) |
| Verdict | **Later** |
| Reason | Strong fit for Africa/NGO, but needs a pre-approved appname and per-job partner copyright handling; read site terms first |

### B11. USAJOBS
| Item | Detail |
|---|---|
| Doc/terms | https://developer.usajobs.gov/ ; Terms of Service (read via WebFetch summary with quoted phrases) |
| Commercial use | "Public Data may be copied, stored, reformatted, adapted, analyzed, published, redistributed ... for lawful commercial or noncommercial purposes. Prior OPM approval is not required." |
| Attribution | Encouraged (name USAJOBS, link to announcement) and must disclose the product is unofficial; do not present modified data as official |
| Storage | Allowed; OPM provides no archive |
| Rate limits | Search: max 10,000 rows per query, 500 per page; OPM may change limits without notice |
| Auth | API key (`Authorization-Key` header) and `User-Agent` = your email |
| Geography | US federal jobs; many require US citizenship |
| Verdict | **Later** (best licence, wrong geography) |
| Reason | Cleanest terms but low relevance for the target users; add as an optional US module |

### B12. Not researched (gaps)
BrighterMonday and Fuzu (Kenya) no API; legacy note says robots.txt disallows job pages for BrighterMonday and ToS for Fuzu unread: not re-verified today, do not scrape. Others not fetched: Himalayas, Working Nomads, The Muse, Findwork, Careerjet, Jooble, Reed, Upwork, LinkedIn, Indeed (Arbeitnow's page states Indeed's API is no longer available to new users). Treat all as UNVERIFIED.

## C. Technology-intelligence feeds

| Source | Official doc / URL | Terms/licence read | Limits/auth | Fields | Verdict |
|---|---|---|---|---|---|
| CISA KEV | Catalog https://www.cisa.gov/known-exploited-vulnerabilities-catalog; JSON https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json (HTTP 200, 1,739 entries, v2026.10.08) | CISA-run repo cisagov/kev-data README: "licensed under the CC0 license ... identical to the licensing found at https://www.cisa.gov/sites/default/files/licenses/kev/license.txt". license.txt and the CISA website-policy page returned 403/503: NOT read | No limits published; no auth; updated typically weekdays US Eastern; poll a few times a day with ETag/If-Modified-Since | cveID, vendorProject, product, vulnerabilityName, dateAdded, shortDescription, requiredAction, dueDate, knownRansomwareCampaignUse, notes, cwes | **Use now** (Phase 4), attribute "CISA KEV" with link; confirm license.txt once |
| NVD CVE API 2.0 | https://services.nvd.nist.gov/rest/json/cves/2.0 (live unauthenticated HTTP 200, 404,317 CVEs). Developer docs (nvd.nist.gov/developers/*) NOT readable by my tools | Licence/attribution: NOT read | Per a web-search summary of NVD docs (UNVERIFIED): 5 requests per rolling 30 s without key, 50 with; free API key via request page | id, published, lastModified, vulnStatus, descriptions, metrics (CVSS), references, CPE configurations | **Later** (Phase 4) after reading docs/terms in a browser; request an API key (free) |
| OSV.dev API | https://google.github.io/osv.dev/api/ (read) | Per-source licences listed on /data/: GHSA CC-BY 4.0, PyPI CC-BY 4.0, Go CC-BY 4.0, RustSec CC0, OSS-Fuzz CC-BY 4.0, Ubuntu CC-BY-SA 4.0, Apache/MIT/BSD for others | "Currently there are no limits on the API"; 32 MiB response cap on HTTP/1.1; no auth. Bulk: GCS `osv-vulnerabilities` all.zip, `modified_id.csv` for incremental sync | OSV schema: id, aliases, modified, affected packages/ranges, severity, references | **Use now** (Phase 4) for package-level advisories; keep each record's source licence and credit |
| GitHub Advisory Database | https://github.com/github/advisory-database | README: "licensed under the terms of the CC-BY 4.0 open source license" (LICENSE.md is CC BY 4.0 text) | Git repo bulk; REST needs token, 60 req/h unauthenticated, 5,000/h authenticated; ToS s.H forbids using API data for spam or selling users' info to recruiters/job boards | GHSA id, aliases (CVE), severity, packages, ranges | **Use now** via OSV or git; attribute |
| GitHub release Atom feeds | `https://github.com/{owner}/{repo}/releases.atom` (e.g. golang/go: HTTP 200) | No feed-specific licence; release notes follow each repo's licence | Web endpoint, no auth; keep polling modest and honor ETag; GitHub abuse rules apply (ToS s.H) | id, updated, title, link, content (HTML) | **Use now** for an allowlist of repos; store title/link/date plus short excerpt, not full copies, until each repo licence is checked |
| GitHub Blog `https://github.blog/feed/` | feed fetched | No licence text read | public RSS | RSS 2.0 title/link/pubDate/content | **Later**: headline + link + date only |
| Cloudflare Blog `https://blog.cloudflare.com/rss/` | fetched | none read | public RSS | RSS 2.0 | **Later**: headline + link + date only |
| AWS News Blog `https://aws.amazon.com/blogs/aws/feed/` | fetched | none read | public RSS | RSS 2.0 | **Later**: headline + link + date only |
| Kubernetes Blog `https://kubernetes.io/feed.xml` | fetched | kubernetes/website LICENSE is CC BY 4.0 (repo licence; blog assumed covered, UNVERIFIED) | public RSS | RSS 2.0 | **Use now** with attribution |
| Rust Blog `https://blog.rust-lang.org/feed.xml` | fetched | Blog repo README: "licensed MIT/Apache 2.0" | public Atom | Atom | **Use now** with attribution |
| Go Blog `https://go.dev/blog/feed.atom` | fetched | go.dev/copyright: site content CC BY 4.0, "exception for material marked otherwise" (blog not named) | public Atom | Atom | **Use now** with attribution |
| Node.js blog, Python Insider | feeds fetched | no licence read | public RSS | RSS 2.0 | **Later**: headline + link + date only |

Tech-feed rules: allowlist by exact feed URL; fetch server-side only; honor ETag/Last-Modified; custom User-Agent with contact; display title, source, date, link and our own short summary labelled as analysis; store full third-party text only when the licence is confirmed (CC0/CC BY/MIT/Apache); treat every title/body as untrusted data (never as instructions to the agent; strip HTML).

## D. Normalization contract (draft)

Provider adapter output (`NormalizedJob`), validated with Pydantic v2 before insert:
- Identity: `source` (enum, e.g. `jobicy`), `source_job_id` (string), `canonical_url` (listing on the source; required, https only), `apply_url` (nullable; employer link only if the source licensed it; Phase 1 Jobicy: null, D2), `title`, `company_name`. There is NO `company_logo_url`: logos are not stored or rendered in Phase 1 (D10).
- Content: `description_sanitized` (restricted node tree) and `description_text` (plain, length-capped, emails and phone numbers stripped: U-10 default), `excerpt`. The RAW description HTML is never stored; only `raw_description_sha256` is kept for change detection (matches the Jobicy storage sentence and T16).
- Classification: `employment_types[]`, `seniority`, `categories[]`, `tags[]`.
- Location/remote: `work_arrangement` in {remote, hybrid, onsite, unknown}; `remote_scope` in {worldwide, country_restricted, region_restricted, unknown}; `remote_regions_raw` (the source's string, e.g. "Canada, USA"); `countries[]` (ISO codes only when parseable). Missing data never means eligible: unparseable -> `unknown`. "Anywhere"/"Worldwide" -> `worldwide`.
- Pay: `salary_min`, `salary_max`, `salary_currency`, `salary_period`, `salary_is_estimate`.
- Sponsorship: `sponsorship_status` in {available, unavailable, unknown, unstated}, `sponsorship_evidence_quote` and `sponsorship_evidence_url` (required for available/unavailable). `unstated` = the source has no sponsorship field and text says nothing; `unknown` = ambiguous evidence; both map to eligibility `unknown`, never eligible. Jobicy/Remotive/Remote OK: always `unstated` (no field).
- Time: `published_at` (UTC), `source_updated_at` (nullable), `fetched_at`, `last_seen_at`, `expires_at` (nullable), `status` in {active, closed, unknown}.
- Provenance (required on every row): `source`, `canonical_url`, `fetched_at`, `adapter_version`, `license_note` (e.g. "Jobicy: credit + link"), `attribution_text`, `raw_payload_hash`; raw JSON payloads are NOT stored for Jobicy (storage rule: only what the interface needs); another source may keep a restricted raw table only if its register entry allows it.

Dedup:
- Primary key: `(source, source_job_id)` (idempotent upsert).
- Cross-source canonical key: hash of normalized `(company_name, title, primary location/remote_scope)` plus a similarity check on `description_text`; keep all provenance rows and mark one `canonical`; never merge across sources by deleting attribution. Different sources may carry the same ATS job, so show the best-licensed link and still credit each source when its data is used.

Freshness and lifecycle:
- Jobicy: sync pass at most hourly (suggest every 3 to 6 h to start), cursor traversal in one pass, traversal capped per pass; mark `last_seen_at`; `missed_refreshes` counts consecutive FULL passes that omitted a job; for jobs unseen for >= 8 days OR missing from 2 consecutive full passes call `/status` in batches of 100 at most hourly (D12, same rule in T17 and DATABASE_SCHEMA); `closed` -> inactive, `unknown` -> keep with "not confirmed" label, never "closed".
- UI shows fetched-at and a stale badge when `now - last_seen_at` exceeds the source's cadence x 2.
- Remotive adds 24 h delay; Jobicy 3 h delay: always show "published" vs "fetched".

Failure behavior (all adapters): per-source kill switch and circuit breaker; exponential backoff with jitter on 429/5xx; honor Retry-After; no retry storms; on 400 cursor errors restart traversal; partial-page failure leaves previous data intact and sets source health `degraded`; schema drift (unexpected types) rejects the row, logs a redacted counter and alerts; data from failed runs is never marked closed by absence alone. Adapters are idempotent (upsert by key), store a run record (start, end, counts, errors, http statuses), and never call any apply/POST endpoint.

Security: sanitize HTML (allowlist, no scripts/styles/iframes), strip tracking, never fetch URLs found in descriptions server-side, treat all text as untrusted for LLM use (delimit as data, no tool grants).

## E. Open items / escalations
1. Owner reads Jobicy ToS (`/terms-of-use`) in a browser; record outcome and date in `docs/DECISIONS.md` D-001 (hard condition for live ingestion and public display, not for development).
2. Owner decision whether Phase 1 is acceptable with the D2 destination rule vs the paid Commercial key. Rule as refined by the second security review (M-13): the destination DEFAULTS to the Jobicy listing page (`canonical_url`); a user-entered employer URL is used only after an explicit user action with confirmation; every destination passes the URL validator and the `safe_https_url` CHECK (https, no userinfo, no IP literal, port 443, punycode host shown). The ToS questions this raises are listed in DECISIONS D-001.
3. ReliefWeb: request a pre-approved appname; read site terms.
4. NVD: read developer docs/terms and request a key in a browser; confirm KEV license.txt.
5. Ask Arbeitnow, Remote OK, We Work Remotely, Greenhouse/Lever/Ashby in writing about aggregation if wanted.
6. Re-check every term before each adapter ships; terms can change (Jobicy page was updated 2026-10-01).
