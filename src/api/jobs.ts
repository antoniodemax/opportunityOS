// Jobs and matching endpoints EP-JOB-01..04 and EP-MATCH-01 (API_SPEC 6; docs/MATCHING.md).
// Hand-typed. Contract notes and ASSUMPTIONS (no backend route exists yet):
// - `fit.score` and component `value` may be a JSON number (API_SPEC example) or a decimal
//   string (backend/app/matching/engine.py serialization); both are accepted.
// - list `fit.scored_components` is a count (API_SPEC 6.1); detail uses the engine's list of
//   names. Both forms are accepted and reduced to what the UI needs.
// - detail description field is `description_sanitized` (the sanitizer node tree, T16), with
//   `description` accepted as an alias; it is passed to <SafeContent>, which re-validates it.
// - salary object: {min, max, currency, period}, all nullable.
// - PUT /jobs/{id}/state answers 204; POST /jobs/{id}/reports answers a JSON object.
// - report `reason` values are not in the spec; REPORT_REASONS is our proposal.

import { apiPath, type ApiClient } from './client.ts'
import {
  anyObject,
  arr,
  bool,
  DecodeError,
  id,
  isRecord,
  numberish,
  oneOfOr,
  optArr,
  optBool,
  optNumberish,
  optStr,
  optTimestamp,
  record,
  str,
} from './decode.ts'

export const ARRANGEMENTS = [
  'worldwide_remote',
  'country_remote',
  'remote_region_unstated',
  'hybrid',
  'onsite',
  'unknown',
] as const
export type WorkArrangement = (typeof ARRANGEMENTS)[number]

export const FRESHNESS = ['fresh', 'stale', 'may_be_closed', 'unknown'] as const
export type Freshness = (typeof FRESHNESS)[number]

export const SPONSORSHIP_STATUSES = ['available', 'unavailable', 'unknown', 'unstated'] as const
export type SponsorshipStatus = (typeof SPONSORSHIP_STATUSES)[number]

export const CONSTRAINT_STATUSES = ['eligible', 'ineligible', 'unknown', 'not_applicable'] as const
export type ConstraintStatus = (typeof CONSTRAINT_STATUSES)[number]
export const OVERALL_STATUSES = ['eligible', 'ineligible', 'unknown'] as const
export type OverallEligibility = (typeof OVERALL_STATUSES)[number]

export interface JobSource {
  readonly key: string
  readonly name: string
  readonly attributionText: string
  readonly lastSuccessAt: string | null
  readonly stale: boolean
}

export interface Salary {
  readonly min: number | null
  readonly max: number | null
  readonly currency: string | null
  readonly period: string | null
}

export interface FitSummary {
  readonly score: number | null
  readonly algoVersion: string
  readonly scoredCount: number
  readonly unscored: readonly string[]
}

export interface JobState {
  readonly saved: boolean
  readonly dismissed: boolean
}

export interface JobListItem {
  readonly id: string
  readonly title: string
  readonly company: string
  readonly locations: readonly string[]
  readonly workArrangement: WorkArrangement
  readonly countryRestrictions: readonly string[]
  readonly postedAt: string | null
  readonly fetchedAt: string | null
  readonly freshness: Freshness
  readonly source: JobSource
  readonly canonicalUrl: string
  readonly salary: Salary | null
  readonly sponsorshipStatus: SponsorshipStatus
  readonly state: JobState
  readonly fit: FitSummary | null
  /** True when the server said matching failed for this row (`fit_error: "unavailable"`). */
  readonly fitUnavailable: boolean
  readonly eligibilitySummary: OverallEligibility
}

export interface JobListPage {
  readonly items: readonly JobListItem[]
  /** Items the server sent that did not match the contract; counted, never shown half-decoded. */
  readonly rejectedCount: number
  readonly nextCursor: string | null
  readonly approxTotal: number | null
  readonly partial: boolean
  readonly sortNote: string | null
}

const text = (max: number) => (v: unknown, p: string) => str(v, p, { max })

export function decodeSource(value: unknown, path = 'source'): JobSource {
  const s = record(value, path)
  return {
    key: str(s.key, `${path}.key`, { max: 64 }),
    name: str(s.name, `${path}.name`, { max: 200 }),
    // Non-nullable by contract (FR-SRC-6): a missing attribution rejects the item.
    attributionText: str(s.attribution_text, `${path}.attribution_text`, { max: 300 }),
    lastSuccessAt: optTimestamp(s.last_success_at, `${path}.last_success_at`),
    stale: bool(s.stale, `${path}.stale`),
  }
}

function decodeSalary(value: unknown): Salary | null {
  if (value === null || value === undefined) return null
  const s = record(value, 'salary')
  return {
    min: optNumberish(s.min, 'salary.min'),
    max: optNumberish(s.max, 'salary.max'),
    currency: optStr(s.currency, 'salary.currency', { pattern: /^[A-Z]{3}$/ }),
    period: optStr(s.period, 'salary.period', { max: 20 }),
  }
}

function scoredCount(value: unknown, path: string): number {
  if (Array.isArray(value)) return arr(value, path, text(40), 20).length
  return numberish(value, path)
}

function decodeFitSummary(value: unknown): FitSummary | null {
  if (value === null || value === undefined) return null
  const f = record(value, 'fit')
  return {
    score: optNumberish(f.score, 'fit.score'),
    algoVersion: str(f.algo_version, 'fit.algo_version', { max: 40 }),
    scoredCount: scoredCount(f.scored_components, 'fit.scored_components'),
    unscored: optArr(f.unscored, 'fit.unscored', text(40), 20),
  }
}

function decodeState(value: unknown): JobState {
  if (value === null || value === undefined) return { saved: false, dismissed: false }
  const s = record(value, 'state')
  return { saved: bool(s.saved, 'state.saved'), dismissed: bool(s.dismissed, 'state.dismissed') }
}

export function decodeJobListItem(value: unknown): JobListItem {
  const j = record(value, 'job')
  return {
    id: id(j.id, 'id'),
    title: str(j.title, 'title', { max: 500 }),
    company: str(j.company, 'company', { max: 300 }),
    locations: optArr(j.locations, 'locations', text(200), 50),
    workArrangement: oneOfOr(j.work_arrangement, ARRANGEMENTS, 'unknown'),
    countryRestrictions: optArr(j.country_restrictions, 'country_restrictions', (v, p) => str(v, p, { pattern: /^[A-Z]{2}$/ }), 250),
    postedAt: optTimestamp(j.posted_at, 'posted_at'),
    fetchedAt: optTimestamp(j.fetched_at, 'fetched_at'),
    freshness: oneOfOr(j.freshness, FRESHNESS, 'unknown'),
    source: decodeSource(j.source),
    // Non-nullable by contract; the https check happens at render time (safeExternalUrl).
    canonicalUrl: str(j.canonical_url, 'canonical_url', { max: 2048 }),
    salary: decodeSalary(j.salary),
    sponsorshipStatus: oneOfOr(j.sponsorship_status, SPONSORSHIP_STATUSES, 'unknown'),
    state: decodeState(j.state),
    fit: decodeFitSummary(j.fit),
    fitUnavailable: j.fit_error === 'unavailable',
    eligibilitySummary: oneOfOr(j.eligibility_summary, OVERALL_STATUSES, 'unknown'),
  }
}

export function decodeJobListPage(value: unknown): JobListPage {
  const body = record(value, 'page')
  const rawItems = arr(body.items, 'items', (v) => v, 100)
  const items: JobListItem[] = []
  let rejectedCount = 0
  for (const raw of rawItems) {
    try {
      items.push(decodeJobListItem(raw))
    } catch {
      rejectedCount += 1
    }
  }
  return {
    items,
    rejectedCount,
    nextCursor: optStr(body.next_cursor, 'next_cursor', { max: 2048, pattern: /^[A-Za-z0-9._~-]*$/ }),
    approxTotal: optNumberish(body.approx_total, 'approx_total'),
    partial: optBool(body.partial, 'partial') ?? false,
    sortNote: optStr(body.sort_note, 'sort_note', { max: 300 }),
  }
}

export function listJobs(client: ApiClient, query: string, signal?: AbortSignal): Promise<JobListPage> {
  // `query` is built by filtersToApiQuery (URLSearchParams), never from raw user strings.
  return client.get(`/jobs${query}`, decodeJobListPage, signal)
}

// ---- Match objects (EP-JOB-02 `fit`/`eligibility`, EP-MATCH-01) -----------------------

export interface Evidence {
  readonly source: string
  readonly quote: string | null
  readonly url: string | null
}

export interface FitComponent {
  readonly name: string
  readonly weight: number
  readonly scored: boolean
  readonly value: number | null
  readonly matched: readonly string[]
  readonly missing: readonly string[]
  readonly evidence: readonly Evidence[]
  readonly note: string
}

export interface FitDetail {
  readonly score: number | null
  readonly highFitThreshold: number
  readonly components: readonly FitComponent[]
}

export interface Constraint {
  readonly name: string
  readonly status: ConstraintStatus
  readonly evidence: readonly Evidence[]
  readonly note: string
}

export interface Eligibility {
  readonly overall: OverallEligibility
  readonly constraints: readonly Constraint[]
}

export interface MatchResult {
  readonly algoVersion: string | null
  readonly profileRevision: number | null
  readonly fit: FitDetail | null
  readonly eligibility: Eligibility | null
}

export function decodeEvidence(value: unknown, path: string): Evidence {
  const e = record(value, path)
  return {
    source: str(e.source, `${path}.source`, { max: 100 }),
    quote: optStr(e.quote, `${path}.quote`, { max: 2000 }),
    url: optStr(e.url, `${path}.url`, { max: 2048 }),
  }
}

function decodeComponent(value: unknown, path: string): FitComponent {
  const c = record(value, path)
  const valueNum = optNumberish(c.value, `${path}.value`)
  // A component is scored only if the server says so AND sent a value: missing data must
  // never be displayed as a number.
  const scored = (optBool(c.scored, `${path}.scored`) ?? valueNum !== null) && valueNum !== null
  if (valueNum !== null && (valueNum < 0 || valueNum > 100)) throw new DecodeError(`${path}.value`, 'out of range')
  return {
    name: str(c.name, `${path}.name`, { max: 40 }),
    weight: numberish(c.weight, `${path}.weight`),
    scored,
    value: scored ? valueNum : null,
    matched: optArr(c.matched, `${path}.matched`, text(200), 200),
    missing: optArr(c.missing, `${path}.missing`, text(200), 200),
    evidence: optArr(c.evidence, `${path}.evidence`, decodeEvidence, 50),
    note: optStr(c.note, `${path}.note`, { max: 1000 }) ?? '',
  }
}

export function decodeFitDetail(value: unknown): FitDetail | null {
  if (value === null || value === undefined) return null
  const f = record(value, 'fit')
  const score = optNumberish(f.score, 'fit.score')
  if (score !== null && (score < 0 || score > 100)) throw new DecodeError('fit.score', 'out of range')
  return {
    score,
    highFitThreshold: optNumberish(f.high_fit_threshold, 'fit.high_fit_threshold') ?? 70,
    components: optArr(f.components, 'fit.components', decodeComponent, 20),
  }
}

export function decodeEligibility(value: unknown): Eligibility | null {
  if (value === null || value === undefined) return null
  const e = record(value, 'eligibility')
  return {
    // not_applicable is never an overall value (docs/MATCHING.md); anything unexpected is unknown.
    overall: oneOfOr(e.overall, OVERALL_STATUSES, 'unknown'),
    constraints: arr(e.constraints, 'eligibility.constraints', (v, p) => {
      const c = record(v, p)
      return {
        name: str(c.name, `${p}.name`, { max: 40 }),
        status: oneOfOr(c.status, CONSTRAINT_STATUSES, 'unknown'),
        evidence: optArr(c.evidence, `${p}.evidence`, decodeEvidence, 50),
        note: optStr(c.note, `${p}.note`, { max: 1000 }) ?? '',
      }
    }, 20),
  }
}

export function decodeMatch(value: unknown): MatchResult {
  const m = record(value, 'match')
  const fitRaw = m.fit
  const algo = m.algo_version ?? (isRecord(fitRaw) ? fitRaw.algo_version : undefined)
  return {
    algoVersion: optStr(algo, 'algo_version', { max: 40 }),
    profileRevision: optNumberish(m.profile_revision, 'profile_revision'),
    fit: decodeFitDetail(fitRaw),
    eligibility: decodeEligibility(m.eligibility),
  }
}

export function getMatch(client: ApiClient, jobId: string, signal?: AbortSignal): Promise<MatchResult> {
  return client.get(apiPath`/jobs/${jobId}/match`, decodeMatch, signal)
}

// ---- Detail (EP-JOB-02) ----------------------------------------------------------------

export interface Sponsorship {
  readonly status: SponsorshipStatus
  readonly evidenceQuote: string | null
  readonly evidenceUrl: string | null
}

export interface JobDetail {
  readonly id: string
  readonly title: string
  readonly company: string
  readonly locations: readonly string[]
  readonly workArrangement: WorkArrangement
  readonly arrangementEvidence: readonly Evidence[]
  readonly countryRestrictions: readonly string[]
  readonly postedAt: string | null
  readonly fetchedAt: string | null
  readonly freshness: Freshness
  readonly source: JobSource
  readonly sources: readonly JobSource[]
  readonly canonicalUrl: string
  readonly applyUrl: string | null
  readonly salary: Salary | null
  readonly sponsorship: Sponsorship
  readonly state: JobState
  readonly match: MatchResult
  /** Untrusted node tree; only <SafeContent> may render it. */
  readonly description: unknown
}

export function decodeJobDetail(value: unknown): JobDetail {
  const j = record(value, 'job')
  const source = decodeSource(j.source)
  const sp = j.sponsorship === undefined || j.sponsorship === null ? {} : record(j.sponsorship, 'sponsorship')
  const evRaw = j.arrangement_evidence
  return {
    id: id(j.id, 'id'),
    title: str(j.title, 'title', { max: 500 }),
    company: str(j.company, 'company', { max: 300 }),
    locations: optArr(j.locations, 'locations', text(200), 50),
    workArrangement: oneOfOr(j.work_arrangement, ARRANGEMENTS, 'unknown'),
    arrangementEvidence:
      evRaw === null || evRaw === undefined
        ? []
        : Array.isArray(evRaw)
          ? arr(evRaw, 'arrangement_evidence', decodeEvidence, 20)
          : [decodeEvidence(evRaw, 'arrangement_evidence')],
    countryRestrictions: optArr(j.country_restrictions, 'country_restrictions', (v, p) => str(v, p, { pattern: /^[A-Z]{2}$/ }), 250),
    postedAt: optTimestamp(j.posted_at, 'posted_at'),
    fetchedAt: optTimestamp(j.fetched_at, 'fetched_at'),
    freshness: oneOfOr(j.freshness, FRESHNESS, 'unknown'),
    source,
    sources: j.sources === undefined || j.sources === null ? [source] : arr(j.sources, 'sources', (v, p) => decodeSource(v, p), 20),
    canonicalUrl: str(j.canonical_url, 'canonical_url', { max: 2048 }),
    applyUrl: optStr(j.apply_url, 'apply_url', { max: 2048 }),
    salary: decodeSalary(j.salary),
    sponsorship: {
      status: oneOfOr(sp.status ?? j.sponsorship_status, SPONSORSHIP_STATUSES, 'unknown'),
      evidenceQuote: optStr(sp.evidence_quote, 'sponsorship.evidence_quote', { max: 2000 }),
      evidenceUrl: optStr(sp.evidence_url, 'sponsorship.evidence_url', { max: 2048 }),
    },
    state: decodeState(j.state),
    match: decodeMatch({ algo_version: j.algo_version, profile_revision: j.profile_revision, fit: j.fit, eligibility: j.eligibility }),
    description: j.description_sanitized ?? j.description ?? null,
  }
}

export function getJob(client: ApiClient, jobId: string, signal?: AbortSignal): Promise<JobDetail> {
  return client.get(apiPath`/jobs/${jobId}`, decodeJobDetail, signal)
}

// ---- Writes (EP-JOB-03, EP-JOB-04) -----------------------------------------------------

export function putJobState(client: ApiClient, jobId: string, state: JobState): Promise<void> {
  if (state.saved && state.dismissed) return Promise.reject(new TypeError('a job cannot be both saved and dismissed'))
  return client.request('PUT', apiPath`/jobs/${jobId}/state`, { body: { saved: state.saved, dismissed: state.dismissed } })
}

export const REPORT_REASONS = [
  { value: 'expired', label: 'The job is closed or expired' },
  { value: 'inaccurate', label: 'The details are wrong or misleading' },
  { value: 'spam', label: 'Spam or a scam' },
  { value: 'offensive', label: 'Offensive or discriminatory content' },
  { value: 'other', label: 'Something else' },
] as const
export type ReportReason = (typeof REPORT_REASONS)[number]['value']
export const REPORT_NOTE_MAX = 1000

export async function reportJob(client: ApiClient, jobId: string, reason: ReportReason, note: string): Promise<void> {
  const body: Record<string, string> = { reason }
  if (note.trim() !== '') body.note = note.trim()
  await client.request('POST', apiPath`/jobs/${jobId}/reports`, { body, decode: anyObject })
}

