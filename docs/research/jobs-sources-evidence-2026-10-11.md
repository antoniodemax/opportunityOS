# Raw evidence excerpts: job data sources

Fetched 2026-10-11 with curl/WebFetch. Excerpts are verbatim from the fetched page or live response. Nothing here is legal advice. "Not fetched" means the page returned 403/404/bot-wall and its content was NOT read.

## Jobicy
Source: https://jobicy.com/jobs-rss-feed (HTTP 200, "Updated October 1, 2026"); live GET https://jobicy.com/api/v2/remote-jobs?count=1 (HTTP 200).

> The public and Commercial Jobs APIs return matching listings published in the last 7 days. Use it for job discovery products, research tools, community websites, internal dashboards, and prototypes.

> No account or authentication header is required; url returns the Jobicy listing.

> Both APIs limit the feed to publication dates within the last 7 days, with a 3-hour delay. A job leaving this window may still be open, so its absence from the feed does not mean it has closed.

> The Jobicy API is designed for websites, applications, newsletters, research tools, AI products, and other services that help users discover remote work opportunities. You may use Jobicy listings in your own products and user experiences without requesting individual permission. Keep Jobicy as the original source and preserve the canonical Jobicy job URL when displaying listings. You may create your own interfaces, summaries, categories, search experiences, and additional context around listings. Do not present Jobicy listings as your own original job postings or remove source attribution. Avoid excessive API requests and cache responses where appropriate to provide a reliable experience for everyone. Do not use the API to create spam networks, misleading job databases, or services that negatively affect employers or candidates.

> Most integrations, including job boards, newsletters, career tools, AI assistants, and internal applications, can use the public API without a separate agreement. Contact us only for high-volume commercial partnerships or custom data arrangements.

> A few synchronization passes per day are usually enough. Start a new automated pass no more than once per hour; follow its cursor pages sequentially to complete that pass.

> Handle HTTP 429 with deferred retry. (batch status section: "Rate limits still apply.") Numeric rate limit not published.

> count ... accepts 1-200 and defaults to 200 ... Cursor ... valid for 24 hours ... Changing filters, modifying a cursor, or using an expired cursor returns HTTP 400.

> Mark a listing as closed only after an explicit closed result; unknown means its public status cannot be confirmed. ... GET https://jobicy.com/api/v2/remote-jobs/status?ids=123456,... Verify up to 100 Jobicy job IDs at once ... Batch stored IDs into groups of 100 and run routine status synchronization hourly or less often.

> Can the job description contain HTML? Yes. Treat jobDescription as HTML and sanitize it according to the security rules of your application.

> Optional Commercial Jobs API ... To receive the original ATS application URL in url, create an API key ... each job with an available direct application URL costs $0.01 once per API key.

Live response envelope: `"friendlyNotice":"Thanks for using Jobicy API! Please ensure Jobicy is clearly credited with a direct link to the source, and all application buttons redirect to the original job URL provided in this feed."`

Job fields (docs + live sample): id, url, jobSlug, jobTitle, companyName, companyLogo, jobIndustry[], jobType[], jobGeo (string), jobLevel, jobExcerpt, jobDescription (HTML), pubDate, salaryMin/Max/Currency/Period (when supplied). No sponsorship field. Live sample of 200 jobs, jobGeo values: USA 75, UK 11, Europe 7, "Canada, USA" 7, Brazil 6, APAC 6, Germany 5, Philippines 5, LATAM 4, Canada 4, Anywhere 4, EMEA 4. `geo=africa` returned HTTP 400 (not a valid slug); `?get=locations` returns slugs incl. anywhere, apac, emea, latam, and country slugs.

Not fetched (HTTP 403 to curl and WebFetch): https://jobicy.com/terms-of-use, /terms, /terms-of-service. Footer on the docs page says "Use of content requires a clickable source link." and links "Terms of Service". The binding Terms of Service were NOT read.

Addendum 2026-10-11 (remediation D12): the excerpts above were assembled from fetches and some were joined from separate sentences or abridged; treat them as excerpts. The authoritative verbatim quotes WITH the page's section names (Fair use, "No approval required", storage sentence "Store only what your interface needs and retain the Jobicy listing URL.", the 429 line, "Public responses can be cached for 60 seconds.", count default 200, once-per-hour) are in `docs/research/jobicy-terms-snapshot-2026-10-11.md`, together with a digest and the actual output of `scripts/verify_jobicy_terms.sh`. Paraphrase markers: anything in this file that is not inside a `>` quote block or backticks is a paraphrase, including "Numeric rate limit not published" (an absence of a statement). Corrections found on re-read: the docs page also says "Store only what your interface needs" (storage), so descriptions are stored only as sanitized text plus a hash of the raw HTML; and the page offers an affiliate `?u=` URL parameter, which this project does NOT use.

## Remotive
Source: https://github.com/remotive-com/remote-jobs-api README (raw), https://remotive.com/api-documentation (HTTP 200, fetched via curl), live GET https://remotive.com/api/remote-jobs?limit=1.

> API documentation and access is granted so that developers can share our jobs further. Please do not submit Remotive jobs to third Party websites, including but not limited to: Jooble, Neuvoo, Google Jobs, LinkedIn Jobs.

> Please link back to the URL found on Remotive AND mention Remotive as a source ... If you don't do that, we'll terminate your API access.

> Jobs displayed are delayed by 24 hours ... Displaying our jobs in order to collect signups/email addresses to show a listing constitutes a breach of our terms of services. We offer a private, paid-for API ...

> we advise max. 4 times a day ... excessive requests (more than 2x per minute) will be blocked.

Live legal notice adds: "(starting budget is $5k/mo)" for the private API.

Fields: id, url, title, company_name, company_logo(_url), category, tags[], job_type, publication_date, candidate_required_location (free text, e.g. "Worldwide", "USA, Canada, USA timezones"), salary (free text), description (HTML). No sponsorship field.
Live check 2026-10-11: `limit=500` returned job-count 18 (only 18 active listings); candidate_required_location: Worldwide 6, others region lists.
https://remotive.com/terms returned 404 (not a terms page).

## Remote OK
Source: https://remoteok.com/api (HTTP 200), https://remoteok.com/legal (HTTP 200 with browser UA).

First element of the API array:
> API Terms of Service: Please link back (with follow, and without nofollow!) to the URL on Remote OK and mention Remote OK as a source, so we get traffic back from your site. If you do not we'll have to suspend API access. Please don't use the Remote OK logo without written permission as it's a registered trademark, please DO use our name Remote OK though.

/legal: "You agree to link back with a web hyperlink or in-app hyperlink to our site on the page or app screen where you use the data from our APIs or site." and "Copyright in Remote OK's websites, apps, communities and its properties rests with Remote OK unless otherwise stated." No explicit statement on storage, caching, commercial reuse, redistribution, or rate limits was found in /legal. Governing law Singapore.
Fields: slug, id, epoch, date, company, company_logo, position, tags[], description (HTML), location (often empty), apply_url, salary_min/max (0 when absent), logo, url. No sponsorship field.

## We Work Remotely
https://weworkremotely.com/remote-jobs.rss returned HTTP 200 (RSS 2.0, `<ttl>60</ttl>`, items with title, region, country, state, skills, category, type, description, guid). https://weworkremotely.com/remote-job-rss-feed and /terms returned HTTP 403 (not read), so no usage terms were read. robots.txt: `Allow: /` with Disallow only for admin/account paths (no statement about feeds). Terms: NOT read.

## Arbeitnow
Sources: https://www.arbeitnow.com/blog/job-board-api (200), live https://www.arbeitnow.com/api/job-board-api (200), https://www.arbeitnow.com/terms (200).

Doc: "Free Job Search API ... requires no API key ... provides jobs from multiple job sources ... mostly from Applicant Tracking Systems (ATS) such as Greenhouse, SmartRecruiters, Join.com, Team Tailor, Recruitee, Comeet". "Includes a field remote ..." "To find jobs with visa sponsorship, you can use the parameter visa_sponsorship and set it to true or false." "I offer a custom, private, tailored API endpoint for you for a monthly fee." UK variant: https://www.arbeitnow.co.uk/api/job-board-api.
Live `meta.terms`: "This is a free public API for jobs, please do not abuse. I would appreciate linking back to the site. By using the API, you agree to the terms of service present on Arbeitnow.com". `meta.info`: "Jobs are updated every hour and order by the `created_at` timestamp. Use `?page=` to paginate." per_page 325.
ToS section 11: "You also agree to providing a link back to Arbeitnow.com on your platform. We may revoke the permission to use API at any time." Elsewhere in the ToS licence clause: "Permission is granted to temporarily download one copy of the materials ... for personal, non-commercial transitory viewing only ... you may not: ... use the materials for any commercial purpose, or for any public display". Whether API data counts as "materials" is ambiguous.
Fields: slug, company_name, title, description (HTML), remote (bool), url, tags[], job_types[], location, created_at (epoch). Geography: Germany/Europe (and UK on the .co.uk host).

## Adzuna
Sources: https://developer.adzuna.com/overview (200), https://developer.adzuna.com/docs/terms_of_service (200), https://developer.adzuna.com/docs/search (200).

> The Adzuna API may be used for: Publishing Adzuna ad listings; Publishing Jobsworth salary estimates; Personal research

> Default API access limits: 25 hits per minute, 250 hits per day, 1000 hits per week, 2500 hits per month

> Any other use of the Adzuna API by a commercial, government or academic organisation ... is permitted subject to a 14 day trial period. ... After the trial period ends, a licence agreement may be required.

> An API user shall label each displayed advert with the phrase "Adzuna" at least 116 X 23 pixels in size, wherein the word "Adzuna" shall be hyperlinked to http://www.adzuna.co.uk or the relevant local domain

> Upon termination ... an API user shall immediately remove all insertion codes and data acquired from Adzuna from all pages of its web sites.

> An API user agrees to direct all queries via Adzuna. Any attempt to contact a third party, even where they provide listings content, will be considered a breach ...

> Any usage that appears to be an attempt to extract Confidential Information for commercial reuse will immediately be considered a breach ... Creation of multiple accounts for a single entity or individual will immediately be considered misuse

Auth: app_id + app_key query params. Endpoint pattern `https://api.adzuna.com/v1/api/jobs/{country}/search/{page}`. The country list was NOT on any fetched doc page; unauthenticated probes of /jobs/ke/search/1 and /jobs/za/search/1 returned an HTML error page (no information about coverage). Kenya coverage: unverified.

## Greenhouse Job Board API
Source: https://developers.greenhouse.io/job-board.html (200).
> Job Board data is publicly available, so authentication is not required for any GET endpoints. Only the application submission endpoint (POST https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs/{id}) requires Basic Auth.
`?content=true` adds descriptions; `pay_transparency=true` adds pay_input_ranges. No rate limit, no reuse/licence/attribution terms found on this page.

## Lever Postings API
Source: https://github.com/lever/postings-api README (raw, 200).
> all job postings in the `published` state are publicly viewable. ... should either send applicants to the jobs site hosted at your Lever-hosted job site or build your own detail view and application form on top of our JSON API.
GET `https://api.lever.co/v0/postings/SITE?mode=json` (EU: api.eu.lever.co). Fields include workplaceType (unspecified|on-site|remote|hybrid), salaryRange, hostedUrl, applyUrl. Only rate limit stated: POST applications, "more than 2 application POST requests per second" returns 429. No reuse/licence terms for third-party aggregation found.

## Ashby Job Postings API
Source: https://developers.ashbyhq.com/docs/public-job-posting-api (200).
> This API allows you to get data for all currently published Job Postings for your organization. If you host your own careers page, you can use this data to populate it.
`GET https://api.ashbyhq.com/posting-api/job-board/{JOB_BOARD_NAME}?includeCompensation=true`; fields include isListed, isRemote, workplaceType, descriptionHtml/Plain, publishedAt, compensation. Intended for an organization's own careers page. No third-party aggregation licence stated. Rate limits not found.

## ReliefWeb
Source: https://apidoc.reliefweb.int/ (200). Terms page https://reliefweb.int/terms-conditions returned HTTP 202 empty body to curl and 403 to WebFetch (NOT read).
> All versions require the appname parameter. From 1 November 2025, you need to use a pre-approved appname.
> Anyone can use the ReliefWeb API. Reports, Jobs and Training data available via ReliefWeb API is contributed by information partners and may contain copyrighted material owned by the original source. You should respect the intellectual property rights of the original source when using content retrieved through the API.
> The maximum number of entries returned per call is 1000. The maximum number of calls allowed per day is 1000. ... There are no fees associated with the use of ReliefWeb API.
Site footer: "Except where otherwise noted, content on this site is licensed under a Creative Commons Attribution 4.0 International license." (site-wide footer; jobs are partner content, see above).

## USAJOBS
Sources: https://developer.usajobs.gov/guides/terms-of-service (WebFetch summary with quoted phrases), /guides/rate-limiting, /guides/authentication (curl 200).
> "Public Data may be copied, stored, reformatted, adapted, analyzed, published, redistributed," ... "used for lawful commercial or noncommercial purposes." "Prior OPM approval is not required."
> "OPM encourages users to identify USAJOBS as the source, link to the current official job announcement" and "disclose that an unofficial product or service is not operated, sponsored, approved, or endorsed by OPM."
> "OPM may establish or revise rate limits ... OPM may implement immediate limits without advance notice."
Rate limiting page: "Maximum of 10,000 rows per query", "Maximum of 500 rows per page" (Search Jobs API).
Auth: headers `User-Agent: <your email>` and `Authorization-Key: <key>`, host data.usajobs.gov (from authentication guide).
