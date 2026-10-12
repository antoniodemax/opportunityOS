# Matching: fit and eligibility (algorithm `fit-1`)

Status: draft from P1-T20 (pure module only). The planning-agent should review the wording, and these rules are open to owner review. The code is `backend/app/matching/` and the tests are `backend/tests/unit/matching/`. The golden vectors are in `backend/tests/vectors/fit_v1.json`.

## Non-claims
- "Fit" measures how well a posting lines up with the user's stated, confirmed profile. It is not a probability or likelihood of being hired, and no copy may describe it that way (FR-MATCH-1.4).
- Eligibility is shown beside fit and never folded into it (FR-MATCH-3.1). A high-fit job (fit of 70 or more) with an `ineligible` constraint is flagged as `high_fit_ineligible`.
- Sponsorship and location results are informational only. They are not legal or immigration advice.

## Inputs
- Profile: only facts with source `user_entered` or `confirmed_from_extraction` are used. `resume_extracted` drafts are ignored (FR-PROF-3.2).
- **Wiring requirement (T20 service, review L7).** The pure module enforces provenance only for skills, because only `Skill` carries a source. The T20 wiring (`jobs/matching_service.py`) must build the whole `ProfileSnapshot` from confirmed facts only, through the single `confirmed_facts(scope)` read path, and that covers every field: seniority, role preferences, arrangements, salary, countries, relocation, sponsorship need and languages. A test in that task must prove no unconfirmed value reaches `match()`.
- Fail closed on bad values (review M1):
  - `NormalizedJob.work_arrangement` and `sponsorship_status`, and the profile's `work_arrangements`, are coerced in `__post_init__`. Any value outside the enum becomes `unknown`; an unrecognised sponsorship value is never read as `unavailable`.
  - The eligibility rules also branch explicitly on every value and send anything unrecognised to `unknown`, so a value forced past the constructor still can't reach `eligible`.
  - Country codes must be two ASCII letters. An invalid current country is treated exactly like a missing one (review L9). An invalid code in a job's country list makes location `unknown`.
- Job: the matching-relevant fields of `jobs` (DATABASE_SCHEMA 5.3), plus an optional list of structured skill tags and stated required languages.
- The module is pure: it does no DB, network or clock access and imports nothing else from the project.

## Fit components (weights sum to 100)
Each component has a value from 0 to 100 and reports its weight, the matched and missing items, the evidence, and a note. A component whose input data is missing is marked **not scored**. It is left out of the weighted mean rather than counted as 0 or 100. If no component is scored, the fit is `null`.

| Component | Weight | Rule |
|---|---|---|
| skills | 40 | If the job lists skill tags: matched / listed. Otherwise: the user's skills that appear as whole terms in the title or description, scored as `min(mentions, 5) / 5`. Matching is case-insensitive and keeps terms like C++ and .NET intact, so "Go" does not match "Google". Free-text search uses only skills of 3 or more characters, or skills containing a symbol (C#, F#). Short plain words such as Go, R and C collide with ordinary English ("Ready to go! R&D team. Plan C."), so they count only against structured tags (review L3). If none of the user's skills are searchable, the component is not scored. Not scored if the profile has no confirmed skills. |
| seniority | 15 | Ladder: intern < junior < mid < senior < lead < principal < executive. Common synonyms are mapped: entry/jr = junior, sr = senior, staff = lead, director = executive. Same level scores 100, one level apart 50, further apart 0. Not scored if either side is missing or the job's wording isn't recognised. |
| role | 20 | A preference that appears as a phrase in the title scores 100. A preference that shares a word with the title scores 50. Otherwise 0. |
| arrangement | 15 | The job's arrangement is among the user's accepted ones: 100. The job is `remote_region_unstated` and the user accepts a remote arrangement: 50. Otherwise 0. Not scored when the job's arrangement is `unknown`. |
| salary | 10 | Compared only when the currency and period are the same; there is no conversion. If the job's top figure (the max, or the min when no max is given) is at or above the user's minimum: 100. Otherwise `job_top / user_min`. |

Arithmetic is exact rational math. Each component value and the final score are rounded once to 1 decimal, half-up. Input order and the hash seed never change the result; the golden tests check this across runs and `PYTHONHASHSEED` values.

High fit means a fit of 70 or more (FR-MATCH-3.1).

## Work-arrangement taxonomy (FR-MATCH-4)
The classifier maps a source's location text to one of: `worldwide_remote`, `country_remote` (with ISO country codes), `remote_region_unstated`, `hybrid`, `onsite` or `unknown`. Each result cites the field name and the exact text span it came from.
- "Remote" with no region is `remote_region_unstated`, never worldwide.
- Regions such as Europe or EMEA, unknown places and partial parses are all `unknown`.
- A list of countries maps to `country_remote` when the job is remote, `onsite` when the source says it is not remote, and `unknown` otherwise.

## Eligibility constraints
Constraint statuses are `eligible`, `ineligible`, `unknown` and `not_applicable`. Missing or ambiguous data is always `unknown`, never `eligible`.

**Overall** is computed from the constraints:
- `ineligible` if any constraint is `ineligible`.
- `eligible` if at least one constraint is `eligible` and every other one is `eligible` or `not_applicable`.
- Otherwise `unknown`.

`not_applicable` is only ever a constraint status. It is never the overall result.

**location**
- `worldwide_remote` is eligible for any profile.
- `remote_region_unstated` and `unknown` are always `unknown`.
- `country_remote` compares the stated country list with the user's current country. If the list is empty, the result is `unknown`.
- Any arrangement outside the taxonomy is `unknown`.
- `onsite` and `hybrid` compare the countries of the job's locations with the user's current country. If no country is known, the result is `unknown`.
- If the user's current country is on the list, the result is `eligible`.
- A user who sets relocation to `yes` and whose target countries include a listed country is also `eligible`. With relocation `yes` and target countries that don't include one, the result is `ineligible`. With relocation `yes` and no target countries, it is `unknown`.
- If the user's current country is known and not on the list, and relocation is `no`, the result is `ineligible`.
- If relocation is unstated, the result is `ineligible` for country-restricted remote. Remote residency rules rarely involve moving, so a known country outside the list is enough. For on-site and hybrid it stays `unknown`, because moving is part of taking such a job. Relocation `conditional` stays `unknown`.

**sponsorship (applicability rule)**
- The constraint applies only when the user states `sponsorship_needed` as `yes` or `unsure`.
  - `no`: `not_applicable`. The constraint stays in the output so the UI can show it, but it never pulls overall to `unknown`. This lets a user who needs no sponsorship be overall `eligible` for a worldwide-remote Jobicy job, whose sponsorship is always `unstated`.
  - Not stated: `unknown`, because missing data is never eligible.
- When the constraint applies, FR-MATCH-5.2a holds unchanged: job `unstated` or `unknown` gives `unknown`, never `eligible`.
- `available` or `unavailable` counts only with both a verbatim evidence quote and an evidence URL (D3). Without them the result is `unknown`.
- `available` gives `eligible`.
- `unavailable` gives `ineligible` for `yes` and `unknown` for `unsure`.

**language**
- Present only when the posting states required languages.
- If the user lists no languages, the result is `unknown`.
- If every required language is in the user's list, `eligible`. Otherwise `ineligible`.

## Decision note: `not_applicable` (pending sign-off)
Proposed amendment, recorded here for the planning-agent and owner. The PRD and DECISIONS updates are owned by the coordinator.
- **What:** the eligibility constraint statuses gain `not_applicable`. Today it is used only when the sponsorship constraint doesn't apply because the user stated `sponsorship_needed = 'no'`. It is ignored when computing overall, and it is never itself an overall value.
- **Amends:**
  - PRD FR-MATCH-3.2, which lists the constraint statuses as eligible, ineligible and unknown.
  - IMPLEMENTATION_PLAN P1-T20 acceptance item 3, which lists `eligible|ineligible|unknown`.
  - API_SPEC 6.2's eligibility object.
- **Why:** under a literal reading, every Jobicy job (sponsorship always `unstated`) would be overall `unknown` for every user, including users who need no sponsorship.
- **Unchanged:**
  - FR-MATCH-5.2a holds for users who answer `yes` or `unsure`.
  - A missing answer is still `unknown`, so missing data is never eligible.
- **Status:** PROPOSED. Implemented in `fit-1`, pending planning-agent and owner sign-off. If it is rejected, revert it before any `match_results` row is stored; otherwise it needs a version bump.

## Versioning
- Every result carries `algo_version = "fit-1"`, which is stored in `match_results` (FR-MATCH-1.3).
- Changing any expected golden value requires a new `algo_version` and a new vector file. The old file stays and keeps passing, so past scores can be recomputed (FR-MATCH-8).
- `fit_v1.json` has not been released yet. Its edits so far, including the applicability rule, were made before any result was stored.

## Open points for review
- API_SPEC 6.2 lists constraint statuses as eligible / ineligible / unknown. `not_applicable` needs adding there, and the UI (T24) needs to render it.
- The skills fallback that scores mentions in the posting text exists because the `jobs` table has no skills column. It can be revisited if an adapter supplies skill tags.
