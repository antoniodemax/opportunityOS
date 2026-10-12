// Job list filters (EP-JOB-01 query, API_SPEC 6.1) kept in the page URL so a filtered view
// can be bookmarked and the back button works. Every value from the URL is untrusted: only
// allowlisted keys and values survive parseFilters. Pure; unit-tested in filters.test.ts.
import { ARRANGEMENTS, type WorkArrangement } from '../../api/jobs.ts'
import { SENIORITIES, type Seniority } from '../../api/profile.ts'

export const STATE_FILTERS = ['hidden_dismissed', 'all', 'saved', 'dismissed'] as const
export type StateFilter = (typeof STATE_FILTERS)[number]
export const SORTS = ['posted_desc', 'fit_desc'] as const
export type Sort = (typeof SORTS)[number]
export const POSTED_WITHIN = [1, 3, 7, 14, 30, 90, 365] as const

export const Q_MAX = 200
export const COMPANY_MAX = 200
const MAX_REPEAT = 20

export interface JobFilters {
  readonly q: string
  readonly company: string
  readonly workArrangement: readonly WorkArrangement[]
  readonly country: readonly string[]
  readonly seniority: Seniority | null
  readonly hasSalary: boolean | null
  readonly postedWithinDays: number | null
  readonly source: readonly string[]
  readonly state: StateFilter
  readonly includeClosed: boolean
  readonly sort: Sort
}

export const DEFAULT_FILTERS: JobFilters = {
  q: '',
  company: '',
  workArrangement: [],
  country: [],
  seniority: null,
  hasSalary: null,
  postedWithinDays: null,
  source: [],
  state: 'hidden_dismissed',
  includeClosed: false,
  sort: 'posted_desc',
}

const SOURCE_KEY = /^[a-z0-9][a-z0-9_.-]{0,63}$/
const COUNTRY = /^[A-Z]{2}$/

function cleanText(value: string | null, max: number): string {
  if (value === null) return ''
  // eslint-disable-next-line no-control-regex
  return value.replace(/[\u0000-\u001f\u007f]/g, ' ').trim().slice(0, max)
}

function unique<T>(values: readonly T[]): T[] {
  return [...new Set(values)].slice(0, MAX_REPEAT)
}

function pick<T extends string>(value: string | null, allowed: readonly T[]): T | null {
  return value !== null && (allowed as readonly string[]).includes(value) ? (value as T) : null
}

/** Parse a location.search string. Unknown keys and invalid values are dropped. */
export function parseFilters(search: string): JobFilters {
  let params: URLSearchParams
  try {
    params = new URLSearchParams(search)
  } catch {
    return DEFAULT_FILTERS
  }
  const days = Number(params.get('posted_within_days'))
  const hasSalary = params.get('has_salary')
  return {
    q: cleanText(params.get('q'), Q_MAX),
    company: cleanText(params.get('company'), COMPANY_MAX),
    workArrangement: unique(
      params.getAll('work_arrangement').filter((v): v is WorkArrangement => (ARRANGEMENTS as readonly string[]).includes(v)),
    ),
    country: unique(params.getAll('country').map((v) => v.trim().toUpperCase()).filter((v) => COUNTRY.test(v))),
    seniority: pick(params.get('seniority'), SENIORITIES),
    hasSalary: hasSalary === 'true' ? true : hasSalary === 'false' ? false : null,
    postedWithinDays: Number.isInteger(days) && days >= 1 && days <= 365 ? days : null,
    source: unique(params.getAll('source').filter((v) => SOURCE_KEY.test(v))),
    state: pick(params.get('state'), STATE_FILTERS) ?? DEFAULT_FILTERS.state,
    includeClosed: params.get('include_closed') === 'true',
    sort: pick(params.get('sort'), SORTS) ?? DEFAULT_FILTERS.sort,
  }
}

function toParams(filters: JobFilters, { includeDefaults }: { includeDefaults: boolean }): URLSearchParams {
  const params = new URLSearchParams()
  if (filters.q !== '') params.set('q', filters.q)
  if (filters.company !== '') params.set('company', filters.company)
  for (const v of filters.workArrangement) params.append('work_arrangement', v)
  for (const v of filters.country) params.append('country', v)
  if (filters.seniority !== null) params.set('seniority', filters.seniority)
  if (filters.hasSalary !== null) params.set('has_salary', String(filters.hasSalary))
  if (filters.postedWithinDays !== null) params.set('posted_within_days', String(filters.postedWithinDays))
  for (const v of filters.source) params.append('source', v)
  if (includeDefaults || filters.state !== DEFAULT_FILTERS.state) params.set('state', filters.state)
  if (filters.includeClosed) params.set('include_closed', 'true')
  if (includeDefaults || filters.sort !== DEFAULT_FILTERS.sort) params.set('sort', filters.sort)
  return params
}

/** The page URL's search string ('' when everything is default). */
export function filtersToSearch(filters: JobFilters): string {
  const s = toParams(filters, { includeDefaults: false }).toString()
  return s === '' ? '' : `?${s}`
}

/** The EP-JOB-01 query string, including the keyset cursor and page size. */
export function filtersToApiQuery(filters: JobFilters, cursor: string | null, limit = 25): string {
  const params = toParams(filters, { includeDefaults: true })
  params.set('limit', String(Math.min(Math.max(1, Math.trunc(limit)), 100)))
  if (cursor !== null) params.set('cursor', cursor)
  return `?${params.toString()}`
}

/**
 * True when anything narrows the result set. Used to choose between the two empty states:
 * "no jobs ingested yet" and "nothing matches these filters" (P1-T24).
 */
export function hasNarrowingFilters(filters: JobFilters): boolean {
  return (
    filters.q !== '' ||
    filters.company !== '' ||
    filters.workArrangement.length > 0 ||
    filters.country.length > 0 ||
    filters.seniority !== null ||
    filters.hasSalary !== null ||
    filters.postedWithinDays !== null ||
    filters.source.length > 0 ||
    filters.state === 'saved' ||
    filters.state === 'dismissed'
  )
}

/** Parse a free-text country list ("ke, ng US") into ISO codes; invalid entries are reported. */
export function parseCountryList(input: string): { readonly codes: string[]; readonly invalid: string[] } {
  const parts = input
    .split(/[\s,;]+/)
    .map((p) => p.trim())
    .filter((p) => p !== '')
  const codes: string[] = []
  const invalid: string[] = []
  for (const part of parts) {
    const upper = part.toUpperCase()
    if (COUNTRY.test(upper)) codes.push(upper)
    else invalid.push(part.slice(0, 20))
  }
  return { codes: unique(codes), invalid }
}
