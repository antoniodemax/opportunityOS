# Raw evidence excerpts: technology-intelligence feeds

Fetched 2026-10-11 with curl/WebFetch. Verbatim excerpts unless marked. "Not read" means the page was blocked or not fetched.

## CISA KEV
- Live JSON https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json (HTTP 200, 1.78 MB). Header: `catalogVersion 2026.10.08`, `dateReleased 2026-10-08T20:09:18Z`, `count 1739`. Entry fields: cveID, vendorProject, product, vulnerabilityName, dateAdded, shortDescription, requiredAction, dueDate, knownRansomwareCampaignUse, forensicTriage, notes, cwes.
- https://www.cisa.gov/known-exploited-vulnerabilities-catalog (WebFetch): "The KEV catalog is also available in these formats:" CSV and JSON; page states no update frequency and no terms text, only a "License" link.
- https://raw.githubusercontent.com/cisagov/kev-data/develop/README.md: "typically happens weekdays during normal US Eastern business hours when there are new or updated KEV entries" and "This data repository is licensed under the CC0 license, which allows for universal public domain use of the information here. This is identical to the licensing found at https://www.cisa.gov/sites/default/files/licenses/kev/license.txt."
- The license.txt itself and https://www.cisa.gov/news-events/news/website-policies returned 403/503: NOT read. CC0 claim is therefore from the CISA-run GitHub repo README only.

## NVD
- https://nvd.nist.gov/developers/start-here and sibling developer/FAQ pages returned a 2 KB JS shell to curl and an empty "NVD - Home" title to WebFetch: documentation text NOT read directly.
- Live API works unauthenticated: GET https://services.nvd.nist.gov/rest/json/cves/2.0?resultsPerPage=1 returned HTTP 200, `totalResults 404317`, `format NVD_CVE`, `version 2.0`, fields id, sourceIdentifier, published, lastModified, vulnStatus, descriptions (multi-lang), metrics, references etc. Response header `access-control-allow-headers: accept, apiKey, ...` (API key header name `apiKey`).
- Rate limits: a WebSearch result (not a page fetch) stated NVD docs give 5 requests per rolling 30 s without a key and 50 with a key, and recommends sleeping between requests. Treat as UNVERIFIED until the docs page is read in a browser.
- License/attribution terms: NOT read.

## OSV.dev
- https://google.github.io/osv.dev/api/ (200): "Is the API rate limited? Currently there are no limits on the API." "The API has a response size limit of 32MiB when using HTTP/1.1. There is no limit when using HTTP/2."
- https://google.github.io/osv.dev/data/ (200): per-source licences listed: GitHub Advisory Database (CC-BY 4.0), PyPI Advisory Database (CC-BY 4.0), Go Vulnerability Database (CC-BY 4.0), Rust Advisory Database (CC0 1.0), Global Security Database (CC0 1.0), OSS-Fuzz (CC-BY 4.0), Ubuntu (CC-BY-SA 4.0), OpenSSF Malicious Packages (Apache 2.0), others MIT/BSD/Apache. "converted" feeds: Debian, Alpine, NVD CVEs for open source software. Dumps: `gs://osv-vulnerabilities/all.zip`, per-ecosystem `all.zip`, and `modified_id.csv` for incremental sync (HTTP: https://storage.googleapis.com/osv-vulnerabilities/PyPI/all.zip).
- The OSV record data licence per record varies by source; a separate OSV-wide licence statement was not located in the pages read.

## GitHub Advisory Database
- https://raw.githubusercontent.com/github/advisory-database/main/README.md: "This project is licensed under the terms of the CC-BY 4.0 open source license. Please see our documentation for the full terms." LICENSE.md is the CC BY 4.0 legal text.
- https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features has an "Advisory Database" section; its licence text was not extracted beyond the heading (NOT read in full).

## GitHub API and release feeds
- Rate limits (https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api, 200): "The primary rate limit for unauthenticated requests is 60 requests per hour." Authenticated personal token: 5,000 requests per hour.
- GitHub Terms of Service section H (https://docs.github.com/en/site-policy/github-terms/github-terms-of-service, effective April 27, 2026): "Abuse or excessively frequent requests to GitHub via the API may result in the temporary or permanent suspension"; "You may not use the API to download data or Content from GitHub for spamming purposes, including for the purposes of selling GitHub users' personal information, such as to recruiters, headhunters, and job boards."; "GitHub may offer subscription-based access to our API for those Users who require high-throughput access or access that would result in resale of GitHub's Service."
- Release Atom feed example https://github.com/golang/go/releases.atom (HTTP 200): Atom entries with tag id, updated, title, link, content. Feed licence/terms NOT separately stated; content is each repo's release notes (repo licence governs).

## Official blog feeds (all HTTP 200 on 2026-10-11)
| Feed | Format | Licence evidence read |
|---|---|---|
| https://github.blog/feed/ | RSS 2.0 | none read |
| https://blog.cloudflare.com/rss/ | RSS 2.0 | none read |
| https://aws.amazon.com/blogs/aws/feed/ | RSS 2.0 | none read |
| https://kubernetes.io/feed.xml | RSS 2.0 | kubernetes/website repo LICENSE is "Attribution 4.0 International" (CC BY 4.0) |
| https://blog.rust-lang.org/feed.xml | Atom | blog repo README: "Like everything in Rust, the blog is licensed MIT/Apache 2.0." |
| https://go.dev/blog/feed.atom | Atom | https://go.dev/copyright: "the contents of this site are licensed under the Creative Commons Attribution 4.0 License", code BSD, exception for material marked otherwise; blog posts not named explicitly |
| https://nodejs.org/en/feed/blog.xml | RSS 2.0 | none read |
| https://blog.python.org/feeds/posts/default | RSS 2.0 | none read |
