// Profile endpoints EP-PROF-01..06 (API_SPEC 5; columns from DATABASE_SCHEMA 4).
// Hand-typed. ASSUMPTIONS (no backend route exists yet, recorded in docs/PROGRESS.md):
// - EP-PROF-01 body: {preferences:{...profiles columns...}, counts:{<collection>: n},
//   completeness:{missing:[{field, impact}]}, profile_revision?}.
// - EP-PROF-02 PATCH answers with the same body as EP-PROF-01.
// - EP-PROF-03 answers a bare JSON array; each fact has id, source and the schema columns.
// - EP-PROF-04/05 answer the created/updated fact; EP-PROF-06 answers 204.
// - `languages` is a list of strings.

import { apiPath, type ApiClient } from './client.ts'
import {
  arr,
  DecodeError,
  id,
  numberish,
  oneOf,
  oneOfOr,
  optArr,
  optNumberish,
  optStr,
  record,
  str,
  type Json,
} from './decode.ts'

export const SENIORITIES = ['intern', 'junior', 'mid', 'senior', 'lead', 'principal', 'executive'] as const
export type Seniority = (typeof SENIORITIES)[number]
export const PROFILE_ARRANGEMENTS = ['worldwide_remote', 'country_remote', 'hybrid', 'onsite'] as const
export type ProfileArrangement = (typeof PROFILE_ARRANGEMENTS)[number]
export const SALARY_PERIODS = ['hour', 'day', 'month', 'year'] as const
export type SalaryPeriod = (typeof SALARY_PERIODS)[number]
export const RELOCATION = ['yes', 'no', 'conditional'] as const
export type Relocation = (typeof RELOCATION)[number]
export const SPONSORSHIP_NEEDED = ['yes', 'no', 'unsure'] as const
export type SponsorshipNeeded = (typeof SPONSORSHIP_NEEDED)[number]

export interface Preferences {
  readonly displayName: string | null
  readonly headline: string | null
  readonly seniority: Seniority | null
  readonly rolePreferences: readonly string[]
  readonly workArrangements: readonly ProfileArrangement[]
  readonly salaryCurrency: string | null
  readonly salaryMin: number | null
  readonly salaryMax: number | null
  readonly salaryPeriod: SalaryPeriod | null
  readonly targetCountries: readonly string[]
  readonly relocation: Relocation | null
  readonly sponsorshipNeeded: SponsorshipNeeded | null
  readonly languages: readonly string[]
  readonly currentCountry: string | null
}

export interface MissingItem {
  readonly field: string
  /** Server-stated effect on match accuracy, shown verbatim as text. */
  readonly impact: string
}

export interface Profile {
  readonly preferences: Preferences
  readonly counts: Readonly<Record<string, number>>
  readonly missing: readonly MissingItem[]
  readonly profileRevision: number | null
}

const COUNTRY = /^[A-Z]{2}$/
const CURRENCY = /^[A-Z]{3}$/
const shortText = (v: unknown, p: string) => str(v, p, { max: 200 })

function optEnum<T extends string>(value: unknown, allowed: readonly T[], path: string): T | null {
  return value === null || value === undefined ? null : oneOf(value, allowed, path)
}

export function decodePreferences(value: unknown): Preferences {
  const p = record(value, 'preferences')
  return {
    displayName: optStr(p.display_name, 'display_name', { max: 200 }),
    headline: optStr(p.headline, 'headline', { max: 300 }),
    seniority: optEnum(p.seniority, SENIORITIES, 'seniority'),
    rolePreferences: optArr(p.role_preferences, 'role_preferences', shortText, 50),
    workArrangements: optArr(p.work_arrangements, 'work_arrangements', (v, path) =>
      oneOf(v, PROFILE_ARRANGEMENTS, path),
    ),
    salaryCurrency: optStr(p.salary_currency, 'salary_currency', { pattern: CURRENCY }),
    salaryMin: optNumberish(p.salary_min, 'salary_min'),
    salaryMax: optNumberish(p.salary_max, 'salary_max'),
    salaryPeriod: optEnum(p.salary_period, SALARY_PERIODS, 'salary_period'),
    targetCountries: optArr(p.target_countries, 'target_countries', (v, path) => str(v, path, { pattern: COUNTRY }), 250),
    relocation: optEnum(p.relocation, RELOCATION, 'relocation'),
    sponsorshipNeeded: optEnum(p.sponsorship_needed, SPONSORSHIP_NEEDED, 'sponsorship_needed'),
    languages: optArr(p.languages, 'languages', (v, path) => str(v, path, { max: 60 }), 50),
    currentCountry: optStr(p.current_country, 'current_country', { pattern: COUNTRY }),
  }
}

export function decodeProfile(value: unknown): Profile {
  const body = record(value, 'profile')
  const countsRaw = body.counts === undefined || body.counts === null ? {} : record(body.counts, 'counts')
  const counts: Record<string, number> = {}
  for (const name of COLLECTIONS) {
    if (countsRaw[name] !== undefined) counts[name] = numberish(countsRaw[name], `counts.${name}`)
  }
  const completeness = body.completeness === undefined || body.completeness === null ? {} : record(body.completeness, 'completeness')
  return {
    preferences: decodePreferences(body.preferences),
    counts,
    missing: optArr(completeness.missing, 'completeness.missing', (v, path) => {
      if (typeof v === 'string') return { field: str(v, path, { max: 100 }), impact: '' }
      const item = record(v, path)
      return {
        field: str(item.field, `${path}.field`, { max: 100 }),
        impact: optStr(item.impact, `${path}.impact`, { max: 500 }) ?? '',
      }
    }, 50),
    profileRevision: optNumberish(body.profile_revision, 'profile_revision'),
  }
}

export function getProfile(client: ApiClient, signal?: AbortSignal): Promise<Profile> {
  return client.get('/me/profile', decodeProfile, signal)
}

/** EP-PROF-02: partial update, snake_case keys, null clears a field. */
export function patchProfile(client: ApiClient, patch: Json): Promise<Profile> {
  return client.request('PATCH', '/me/profile', { body: patch, decode: decodeProfile })
}

// ---- Fact collections (EP-PROF-03..06) -------------------------------------------------

export const COLLECTIONS = ['skills', 'experiences', 'educations', 'projects', 'credentials', 'links'] as const
export type Collection = (typeof COLLECTIONS)[number]

export type FieldKind = 'text' | 'longtext' | 'date' | 'url' | 'number' | 'list'

export interface FieldSpec {
  readonly key: string
  readonly label: string
  readonly kind: FieldKind
  readonly required: boolean
  readonly max?: number
  readonly hint?: string
}

export interface CollectionSpec {
  readonly title: string
  readonly singular: string
  /** Field whose value names the fact in lists and confirmations. */
  readonly primary: string
  readonly fields: readonly FieldSpec[]
  /** Date pairs that must be ordered (end on or after start). */
  readonly dateOrder?: readonly [string, string]
}

export const COLLECTION_SPECS: Readonly<Record<Collection, CollectionSpec>> = {
  skills: {
    title: 'Skills',
    singular: 'skill',
    primary: 'name',
    fields: [
      { key: 'name', label: 'Skill', kind: 'text', required: true, max: 100 },
      { key: 'level', label: 'Level', kind: 'text', required: false, max: 50, hint: 'Your own words, e.g. "working knowledge"' },
      { key: 'years', label: 'Years of use', kind: 'number', required: false },
    ],
  },
  experiences: {
    title: 'Experience',
    singular: 'experience',
    primary: 'title',
    fields: [
      { key: 'title', label: 'Title', kind: 'text', required: true, max: 200 },
      { key: 'company', label: 'Company', kind: 'text', required: true, max: 200 },
      { key: 'start_date', label: 'Start date', kind: 'date', required: true },
      { key: 'end_date', label: 'End date', kind: 'date', required: false, hint: 'Leave empty if current' },
      { key: 'description', label: 'Description', kind: 'longtext', required: false, max: 4000 },
    ],
    dateOrder: ['start_date', 'end_date'],
  },
  educations: {
    title: 'Education',
    singular: 'education entry',
    primary: 'institution',
    fields: [
      { key: 'institution', label: 'Institution', kind: 'text', required: true, max: 200 },
      { key: 'credential', label: 'Credential', kind: 'text', required: false, max: 200 },
      { key: 'field', label: 'Field of study', kind: 'text', required: false, max: 200 },
      { key: 'start_date', label: 'Start date', kind: 'date', required: false },
      { key: 'end_date', label: 'End date', kind: 'date', required: false },
    ],
    dateOrder: ['start_date', 'end_date'],
  },
  projects: {
    title: 'Projects',
    singular: 'project',
    primary: 'name',
    fields: [
      { key: 'name', label: 'Name', kind: 'text', required: true, max: 200 },
      { key: 'description', label: 'Description', kind: 'longtext', required: false, max: 4000 },
      { key: 'url', label: 'Link', kind: 'url', required: false, hint: 'http or https only' },
      { key: 'skills', label: 'Skills used', kind: 'list', required: false, hint: 'Comma-separated' },
    ],
  },
  credentials: {
    title: 'Credentials',
    singular: 'credential',
    primary: 'name',
    fields: [
      { key: 'name', label: 'Name', kind: 'text', required: true, max: 200 },
      { key: 'issuer', label: 'Issuer', kind: 'text', required: false, max: 200 },
      { key: 'issued_on', label: 'Issued on', kind: 'date', required: false },
      { key: 'expires_on', label: 'Expires on', kind: 'date', required: false },
      { key: 'url', label: 'Link', kind: 'url', required: false, hint: 'http or https only' },
    ],
    dateOrder: ['issued_on', 'expires_on'],
  },
  links: {
    title: 'Links',
    singular: 'link',
    primary: 'label',
    fields: [
      { key: 'label', label: 'Label', kind: 'text', required: true, max: 100 },
      { key: 'url', label: 'URL', kind: 'url', required: true, hint: 'http or https only' },
    ],
  },
}

export type FactValue = string | number | readonly string[] | null

export const FACT_SOURCES = ['user_entered', 'resume_extracted', 'confirmed_from_extraction'] as const
export type FactSource = (typeof FACT_SOURCES)[number]

export interface Fact {
  readonly id: string
  readonly source: FactSource
  readonly values: Readonly<Record<string, FactValue>>
}

const DATE = /^\d{4}-\d{2}-\d{2}$/

function decodeFieldValue(spec: FieldSpec, value: unknown, path: string): FactValue {
  if (value === null || value === undefined) {
    if (spec.required) throw new DecodeError(path, 'required field missing')
    return null
  }
  switch (spec.kind) {
    case 'number':
      return numberish(value, path)
    case 'list':
      return arr(value, path, (v, p) => str(v, p, { max: 100 }), 100)
    case 'date':
      return str(value, path, { pattern: DATE })
    default:
      return str(value, path, { max: spec.max ?? 2048, allowEmpty: !spec.required })
  }
}

export function decodeFact(collection: Collection, value: unknown): Fact {
  const spec = COLLECTION_SPECS[collection]
  const body = record(value, collection)
  const values: Record<string, FactValue> = {}
  for (const field of spec.fields) values[field.key] = decodeFieldValue(field, body[field.key], `${collection}.${field.key}`)
  return {
    id: id(body.id, `${collection}.id`),
    // Unknown source values are shown as the least trusted kind, never as user-entered.
    source: oneOfOr(body.source, FACT_SOURCES, 'resume_extracted'),
    values,
  }
}

export function decodeFacts(collection: Collection, value: unknown): Fact[] {
  return arr(value, collection, (v) => decodeFact(collection, v), 500)
}

export function listFacts(client: ApiClient, collection: Collection, signal?: AbortSignal): Promise<Fact[]> {
  return client.get(apiPath`/me/profile/${collection}`, (v) => decodeFacts(collection, v), signal)
}

export function createFact(client: ApiClient, collection: Collection, body: Json): Promise<Fact> {
  return client.request('POST', apiPath`/me/profile/${collection}`, { body, decode: (v) => decodeFact(collection, v) })
}

export function updateFact(client: ApiClient, collection: Collection, factId: string, body: Json): Promise<Fact> {
  return client.request('PATCH', apiPath`/me/profile/${collection}/${factId}`, {
    body,
    decode: (v) => decodeFact(collection, v),
  })
}

export function deleteFact(client: ApiClient, collection: Collection, factId: string): Promise<void> {
  return client.request('DELETE', apiPath`/me/profile/${collection}/${factId}`)
}

export function isCollection(value: string): value is Collection {
  return (COLLECTIONS as readonly string[]).includes(value)
}
