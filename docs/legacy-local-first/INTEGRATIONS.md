# Integrations

Fetched and read 2026-10-11 unless marked unverified. Re-check terms before building each adapter.

## Source catalogue
| Source | Access | Limits / terms (as read) | Kenya relevance | Verdict |
|---|---|---|---|---|
| Remotive `GET https://remotive.com/api/remote-jobs` | Public, no auth described. Params: category, company_name, search, limit | Fetch a few times/day (advised max 4/day); over 2/min blocked; 24h delay; must link to Remotive URL and name Remotive; do not resubmit to other job sites; no email-signup use | Remote jobs, location field `candidate_required_location` to filter for Africa/worldwide | Use (Phase 3) |
| ReliefWeb API | Free; `appname` required, pre-approved appname needed from 1 Nov 2025 | Max 1,000 entries/call, 1,000 calls/day; respect content owners' IP | NGO/UN jobs, training; country filter syntax not confirmed on fetched page | Use after owner requests an appname (D-006) |
| Greenhouse Job Board API `GET https://boards-api.greenhouse.io/v1/boards/{token}/jobs` | GET public, no auth; POST application needs auth | Not read for rate limits | Per-company boards the owner chooses | Use for read only; never use the POST endpoint |
| Jobicy API/RSS | Feed/API | Poll no more than hourly; keep canonical Jobicy URL; credit and link; numeric rate limits not published | Remote jobs, geo filter exists | Candidate (Phase 3) |
| Remote OK `https://remoteok.com/api` | JSON | Followable link back and credit required or access suspended; logo is a trademark | Remote jobs | Candidate; descriptions contain injection-like text |
| Adzuna | app_id + app_key | Supported countries not shown on page fetched; Kenya unconfirmed; ToS not read | Unknown | Defer, verify country list |
| BrighterMonday (Kenya) | No API found | robots.txt disallows individual job pages, API/AJAX, and search/filter URLs | High | Do not scrape. Manual add or its email alerts read by owner |
| Fuzu (Kenya) | No API found | robots.txt allows job pages (Kenya sitemap provided), blocks apply-tracking and browse-event APIs; site ToS not read | High | Do not scrape until ToS read; manual add meanwhile |
| Grants.gov / Simpler.Grants.gov | API key (Simpler) | Search-result snippets only, not fetched: unverified | US federal grants, low Kenya relevance | Unverified; skip for now |

Not researched (gaps): Kenyan grant sources (e.g., Kenya government, donor portals), Upwork/Fiverr/LinkedIn (generally restrict automation; not fetched), GitHub-based job lists, newsletters/email alerts parsing.

## Rules for every adapter
- Prefer official API/feed; read robots.txt and ToS; custom User-Agent with contact; cache; obey limits; store attribution and source URL; treat all fields as untrusted; kill switch per adapter.
- Never auto-apply through any ATS endpoint.

## Anthropic API (Phase 4)
- Pricing (per million tokens): Haiku 5.5 $0.10 in / $0.50 out (prompts up to 100k); Sonnet 5.5 $2 in / $10 out; cache hits cheaper. Pricing page showed no free tier; any use costs money and needs owner authorization.
- Injection handling: see SECURITY_PLAN.md.

## Assumptions
- Prices and terms are those on pages fetched today.
## Risks
- ToS drift; attribution breaches cause API termination (Remotive, Remote OK).
- Delisted/expired postings; show fetched-at date.

## Sources
- Remotive: https://github.com/remotive-com/remote-jobs-api
- ReliefWeb: https://apidoc.reliefweb.int/
- Greenhouse: https://docs.greenhouse.io/job-board.html
- Jobicy: https://jobicy.com/jobs-rss-feed
- Remote OK: https://remoteok.com/api
- Adzuna: https://developer.adzuna.com/overview
- BrighterMonday robots: https://www.brightermonday.co.ke/robots.txt
- Fuzu robots: https://www.fuzu.com/robots.txt
- Anthropic pricing: https://platform.claude.com/docs/en/about-claude/pricing
