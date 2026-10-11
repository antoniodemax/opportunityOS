# Jobicy terms snapshot, 2026-10-11

Purpose: a dated, reproducible record of what was read from Jobicy's public developer page and what could NOT be read. Produced by `scripts/verify_jobicy_terms.sh` (curl, sha256sum, grep, jq only; public URLs; no secrets). This is evidence for the owner, not legal advice and not a substitute for the owner reading the binding Terms of Service (docs/DECISIONS.md D-001).

Recorded digest (read by the script; one line, do not reformat):

key_sentences_sha256: 40c6e1aa5972caf20ef60939faef6da9af26fdfd02f6c580a00aa209cb47586d

How the digest is made: the page HTML has tags replaced by spaces and whitespace collapsed; each of the 13 key sentences in the script is extracted with `grep -oiF` (first match) in a fixed order; the extracted lines are hashed. The raw page body is deliberately NOT hashed: two consecutive fetches on 2026-10-11 gave different body hashes (per-request markup), so a body hash would produce false alarms. A changed digest means at least one key sentence was reworded or removed.

## Observed 2026-10-11

| Item | Observation |
|---|---|
| Docs page `https://jobicy.com/jobs-rss-feed` | HTTP 200; page header text "Updated October 1, 2026" |
| Live API `https://jobicy.com/api/v2/remote-jobs?count=1` | HTTP 200, valid JSON; `friendlyNotice` mentions crediting the source; first job has id, url, jobTitle, companyName, jobGeo, jobDescription, pubDate; no sponsorship field; `url` is a `https://jobicy.com/` listing |
| Status endpoint `.../remote-jobs/status?ids=1` | HTTP 200, valid JSON |
| Binding Terms of Service `https://jobicy.com/terms-of-use` | HTTP 403 to curl. NOT READ. OPEN: owner action D-001 |

## Verbatim quotes (with section names), from the plain text of the docs page

Section names are the page's own headings. Quotes are exact text after tag removal.

| Section | Verbatim quote | Used for |
|---|---|---|
| 09 Fair use | "You may use Jobicy listings in your own products and user experiences without requesting individual permission." | permission to build the product |
| 09 Fair use | "Keep Jobicy as the original source and preserve the canonical Jobicy job URL when displaying listings." | attribution and canonical link on every job |
| 09 Fair use | "Do not present Jobicy listings as your own original job postings or remove source attribution." | attribution |
| 09 Fair use | "Avoid excessive API requests and cache responses where appropriate to provide a reliable experience for everyone." | caching is expected |
| 09 Fair use | "Do not use the API to create spam networks, misleading job databases, or services that negatively affect employers or candidates." | prohibited uses |
| 09 Fair use (note) | "No approval required for normal integrations Most integrations, including job boards, newsletters, career tools, AI assistants, and internal applications, can use the public API without a separate agreement. Contact us only for high-volume commercial partnerships or custom data arrangements." | no separate agreement for our use |
| 01 Overview (step "Read the jobs array") | "Store only what your interface needs and retain the Jobicy listing URL." | storage rule (drives raw-HTML-as-hash-only and no logos) |
| FAQ "How often should an integration poll?" | "A few synchronization passes per day are usually enough. Start a new automated pass no more than once per hour; follow its cursor pages sequentially to complete that pass." | scheduler cadence |
| Status section | "Public responses can be cached for 60 seconds." | status endpoint cache |
| Status section | "Batch stored IDs into groups of 100 and run routine status synchronization hourly or less often. Handle HTTP 429 with deferred retry." | status batching, 429 handling |
| FAQ "How many jobs can one request return?" | "The count parameter accepts 1-200 and defaults to 200 for public and Commercial requests. This is a per-page limit." (the page uses an en dash) | page size |
| FAQ "Can I retrieve jobs older than 7 days?" | "No. Both APIs limit the feed to publication dates within the last 7 days, with a 3-hour delay. A job leaving this window may still be open, so its absence from the feed does not mean it has closed." | window, no closed-by-absence |
| Pagination text | "A cursor is valid for 24 hours from the start of the traversal; later pages do not extend its lifetime. Changing filters, modifying a cursor, or using an expired cursor returns HTTP 400" | cursor restart |
| FAQ "Can the job description contain HTML?" | "Yes. Treat jobDescription as HTML and sanitize it according to the security rules of your application." | sanitizer |

Paraphrases (NOT verbatim; do not quote them as Jobicy's words): "Jobicy page says affiliate `?u=` parameters on job URLs earn commission": we do NOT use affiliate parameters (changing the canonical URL needs owner approval). "The free `url` stays on Jobicy": paraphrase of the Commercial-key FAQ ("With an active key and sufficient API wallet balance, url returns the original ATS application URL. If a vacancy has no original application URL, url remains the Jobicy listing").

Not found on the page: a numeric rate limit; a statement about how long stored data may be retained; any statement about sponsorship.

## Script run, 2026-10-11 (actual output)

See "Run record" at the end of this file.

## Run record

Command: `scripts/verify_jobicy_terms.sh` run from the repo root on 2026-10-11 after the digest above was recorded. Exit code 1 because check 9 (binding Terms HTTP 403) FAILs by design until the owner acts.

```
PASS 1 docs page HTTP 200 (https://jobicy.com/jobs-rss-feed)
PASS 2 key sentence present: "You may use Jobicy listings in your own products and user experiences without requesting individual permission."
PASS 3 key sentence present: "Keep Jobicy as the original source and preserve the canonical Jobicy job URL when displaying listings."
PASS 4 key sentence present: "Do not present Jobicy listings as your own original job postings or remove source attribution."
PASS 5 key sentence present: "Avoid excessive API requests and cache responses where appropriate"
PASS 6 key sentence present: "Store only what your interface needs and retain the Jobicy listing URL."
PASS 7 key sentence present: "No approval required for normal integrations"
PASS 8 key sentence present: "Start a new automated pass no more than once per hour"
PASS 9 key sentence present: "Handle HTTP 429 with deferred retry."
PASS 10 key sentence present: "Public responses can be cached for 60 seconds."
PASS 11 key sentence present: "defaults to 200 for public and Commercial requests"
PASS 12 key sentence present: "limit the feed to publication dates within the last 7 days, with a 3-hour delay"
PASS 13 key sentence present: "Treat jobDescription as HTML and sanitize it"
PASS 14 key sentence present: "Changing filters, modifying a cursor, or using an expired cursor returns HTTP 400"
INFO key_sentences_sha256: 40c6e1aa5972caf20ef60939faef6da9af26fdfd02f6c580a00aa209cb47586d
PASS digest: key-sentence digest equals recorded digest
FAIL 9 terms-of-use HTTP 403: OPEN, the owner must read it in a browser (docs/DECISIONS.md D-001)
PASS 10a live API HTTP 200 and valid JSON
PASS 10b envelope friendlyNotice mentions crediting the source
PASS 10c jobs array non-empty
PASS 10d job field present: id
PASS 10d job field present: url
PASS 10d job field present: jobTitle
PASS 10d job field present: companyName
PASS 10d job field present: jobGeo
PASS 10d job field present: jobDescription
PASS 10d job field present: pubDate
PASS 10e no sponsorship field in feed (sponsorship stays 'unstated')
PASS 10f free-tier url is a jobicy.com listing (apply_url stays null)
PASS 11 status endpoint HTTP 200 and valid JSON
----
RESULT: 1 check(s) FAIL
```
