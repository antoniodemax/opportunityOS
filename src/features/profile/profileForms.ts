// Profile form logic (FR-PROF-1..2): drafts as strings, validation, and request bodies.
// UX only; the server re-validates. Pure; unit-tested in profileForms.test.ts.
import {
  COLLECTION_SPECS,
  PROFILE_ARRANGEMENTS,
  RELOCATION,
  SALARY_PERIODS,
  SENIORITIES,
  SPONSORSHIP_NEEDED,
  type Collection,
  type Fact,
  type Preferences,
} from '../../api/profile.ts'
import type { Json } from '../../api/decode.ts'
import { safeHref } from '../../lib/safeContent.ts'
import type { FieldErrors } from '../auth/validation.ts'

export type Draft = Readonly<Record<string, string>>

const DATE = /^\d{4}-\d{2}-\d{2}$/

function validDate(value: string): boolean {
  if (!DATE.test(value)) return false
  const d = new Date(`${value}T00:00:00Z`)
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === value
}

export function splitList(value: string): string[] {
  return [...new Set(value.split(',').map((s) => s.trim()).filter((s) => s !== ''))]
}

export function emptyDraft(collection: Collection): Draft {
  return Object.fromEntries(COLLECTION_SPECS[collection].fields.map((f) => [f.key, '']))
}

export function factToDraft(collection: Collection, fact: Fact): Draft {
  const draft: Record<string, string> = {}
  for (const field of COLLECTION_SPECS[collection].fields) {
    const value = fact.values[field.key]
    draft[field.key] = value === null || value === undefined ? '' : Array.isArray(value) ? value.join(', ') : String(value)
  }
  return draft
}

export type FactResult = { readonly ok: true; readonly body: Json } | { readonly ok: false; readonly errors: FieldErrors }

/**
 * Validate a fact draft and build the request body. Empty optional fields are sent as null so
 * an edit can clear them. `source` is never sent (the server forces `user_entered`).
 */
export function buildFactBody(collection: Collection, draft: Draft): FactResult {
  const spec = COLLECTION_SPECS[collection]
  const errors: Record<string, string> = {}
  const body: Record<string, unknown> = {}
  for (const field of spec.fields) {
    const raw = (draft[field.key] ?? '').trim()
    if (raw === '') {
      if (field.required) errors[field.key] = `${field.label} is required.`
      body[field.key] = field.kind === 'list' ? [] : null
      continue
    }
    switch (field.kind) {
      case 'number': {
        const n = Number(raw)
        if (!Number.isFinite(n) || n < 0 || n > 80 || !/^\d+(?:\.\d)?$/.test(raw)) {
          errors[field.key] = `${field.label} must be a number from 0 to 80 with at most one decimal.`
        } else body[field.key] = n
        break
      }
      case 'date':
        if (!validDate(raw)) errors[field.key] = `${field.label} must be a real date (YYYY-MM-DD).`
        else body[field.key] = raw
        break
      case 'url':
        if (safeHref(raw) === null) errors[field.key] = `${field.label} must start with http:// or https://.`
        else body[field.key] = raw
        break
      case 'list': {
        const items = splitList(raw)
        if (items.some((i) => i.length > 100)) errors[field.key] = 'Each item must be at most 100 characters.'
        else if (items.length > 50) errors[field.key] = 'At most 50 items.'
        else body[field.key] = items
        break
      }
      default:
        if (field.max !== undefined && raw.length > field.max) {
          errors[field.key] = `${field.label} must be at most ${field.max} characters.`
        } else body[field.key] = raw
    }
  }
  if (spec.dateOrder !== undefined) {
    const [start, end] = spec.dateOrder
    const s = body[start]
    const e = body[end]
    if (typeof s === 'string' && typeof e === 'string' && e < s && errors[end] === undefined) {
      errors[end] = 'The end date must be on or after the start date.'
    }
  }
  return Object.keys(errors).length > 0 ? { ok: false, errors } : { ok: true, body }
}

// ---- Preferences (EP-PROF-02) ----------------------------------------------------------

export interface PreferencesDraft {
  readonly displayName: string
  readonly headline: string
  readonly seniority: string
  readonly rolePreferences: string
  readonly workArrangements: readonly string[]
  readonly salaryCurrency: string
  readonly salaryMin: string
  readonly salaryMax: string
  readonly salaryPeriod: string
  readonly targetCountries: string
  readonly relocation: string
  readonly sponsorshipNeeded: string
  readonly languages: string
  readonly currentCountry: string
}

export function preferencesToDraft(p: Preferences): PreferencesDraft {
  return {
    displayName: p.displayName ?? '',
    headline: p.headline ?? '',
    seniority: p.seniority ?? '',
    rolePreferences: p.rolePreferences.join(', '),
    workArrangements: [...p.workArrangements],
    salaryCurrency: p.salaryCurrency ?? '',
    salaryMin: p.salaryMin === null ? '' : String(p.salaryMin),
    salaryMax: p.salaryMax === null ? '' : String(p.salaryMax),
    salaryPeriod: p.salaryPeriod ?? '',
    targetCountries: p.targetCountries.join(', '),
    relocation: p.relocation ?? '',
    sponsorshipNeeded: p.sponsorshipNeeded ?? '',
    languages: p.languages.join(', '),
    currentCountry: p.currentCountry ?? '',
  }
}

function enumOrNull(value: string, allowed: readonly string[], key: string, label: string, errors: Record<string, string>): string | null {
  if (value === '') return null
  if (!allowed.includes(value)) {
    errors[key] = `Choose a valid ${label}.`
    return null
  }
  return value
}

function money(value: string, key: string, errors: Record<string, string>): number | null {
  const raw = value.trim()
  if (raw === '') return null
  if (!/^\d{1,10}(?:\.\d{1,2})?$/.test(raw)) {
    errors[key] = 'Enter an amount like 85000 or 85000.50.'
    return null
  }
  return Number(raw)
}

function countryList(value: string, key: string, errors: Record<string, string>): string[] {
  const items = splitList(value.replace(/[\s;]+/g, ',')).map((c) => c.toUpperCase())
  const bad = items.filter((c) => !/^[A-Z]{2}$/.test(c))
  if (bad.length > 0) errors[key] = `Use two-letter country codes (e.g. KE, DE). Not recognised: ${bad.slice(0, 5).join(', ')}`
  return items.filter((c) => /^[A-Z]{2}$/.test(c))
}

export type PreferencesResult = { readonly ok: true; readonly body: Json } | { readonly ok: false; readonly errors: FieldErrors }

/**
 * Build the full PATCH body. Every field is sent; empty means null (clear). Salary needs
 * currency and period together (FR-PROF-2.2, no silent conversion) and min <= max.
 */
export function buildPreferencesBody(d: PreferencesDraft): PreferencesResult {
  const errors: Record<string, string> = {}
  const currency = d.salaryCurrency.trim().toUpperCase()
  if (currency !== '' && !/^[A-Z]{3}$/.test(currency)) errors.salaryCurrency = 'Use a three-letter currency code (e.g. USD, KES).'
  const min = money(d.salaryMin, 'salaryMin', errors)
  const max = money(d.salaryMax, 'salaryMax', errors)
  const period = enumOrNull(d.salaryPeriod, SALARY_PERIODS, 'salaryPeriod', 'pay period', errors)
  const anySalary = min !== null || max !== null
  if (anySalary && (currency === '' || period === null)) {
    if (currency === '' && errors.salaryCurrency === undefined) errors.salaryCurrency = 'A salary needs a currency.'
    if (period === null && errors.salaryPeriod === undefined) errors.salaryPeriod = 'A salary needs a pay period.'
  }
  if (!anySalary && (currency !== '' || period !== null)) errors.salaryMin = 'Enter a minimum or maximum, or clear the currency and period.'
  if (min !== null && max !== null && min > max) errors.salaryMax = 'The maximum must be at least the minimum.'

  const current = d.currentCountry.trim().toUpperCase()
  if (current !== '' && !/^[A-Z]{2}$/.test(current)) errors.currentCountry = 'Use a two-letter country code (e.g. KE).'
  const arrangements = d.workArrangements.filter((a) => (PROFILE_ARRANGEMENTS as readonly string[]).includes(a))
  const roles = splitList(d.rolePreferences)
  if (roles.some((r) => r.length > 200)) errors.rolePreferences = 'Each role must be at most 200 characters.'
  const languages = splitList(d.languages)
  if (languages.some((l) => l.length > 60)) errors.languages = 'Each language must be at most 60 characters.'
  if (d.displayName.trim().length > 200) errors.displayName = 'At most 200 characters.'
  if (d.headline.trim().length > 300) errors.headline = 'At most 300 characters.'

  const body: Json = {
    display_name: d.displayName.trim() === '' ? null : d.displayName.trim(),
    headline: d.headline.trim() === '' ? null : d.headline.trim(),
    seniority: enumOrNull(d.seniority, SENIORITIES, 'seniority', 'seniority', errors),
    role_preferences: roles,
    work_arrangements: arrangements,
    salary_currency: anySalary ? currency : null,
    salary_min: min,
    salary_max: max,
    salary_period: anySalary ? period : null,
    target_countries: countryList(d.targetCountries, 'targetCountries', errors),
    relocation: enumOrNull(d.relocation, RELOCATION, 'relocation', 'relocation answer', errors),
    sponsorship_needed: enumOrNull(d.sponsorshipNeeded, SPONSORSHIP_NEEDED, 'sponsorshipNeeded', 'sponsorship answer', errors),
    languages,
    current_country: current === '' ? null : current,
  }
  return Object.keys(errors).length > 0 ? { ok: false, errors } : { ok: true, body }
}

/** Server field name (snake_case) to draft key, for mapping 422 details. */
export const PREFERENCE_FIELD_MAP: Readonly<Record<string, string>> = {
  display_name: 'displayName',
  headline: 'headline',
  seniority: 'seniority',
  role_preferences: 'rolePreferences',
  work_arrangements: 'workArrangements',
  salary_currency: 'salaryCurrency',
  salary_min: 'salaryMin',
  salary_max: 'salaryMax',
  salary_period: 'salaryPeriod',
  target_countries: 'targetCountries',
  relocation: 'relocation',
  sponsorship_needed: 'sponsorshipNeeded',
  languages: 'languages',
  current_country: 'currentCountry',
}

export const SOURCE_LABELS: Readonly<Record<Fact['source'], string>> = {
  user_entered: 'Entered by you',
  confirmed_from_extraction: 'Confirmed by you',
  resume_extracted: 'Unconfirmed (not used for matching)',
}

/** Retry hook-up for 401 REAUTH_REQUIRED on a profile write (none is expected in Phase 1). */
export type OnReauthNeeded = (retry: () => void) => void
