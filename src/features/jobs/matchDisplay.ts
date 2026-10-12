// How fit, eligibility, sponsorship, freshness and attribution are worded (docs/MATCHING.md,
// FR-MATCH-1..4, FR-SRC-6, P1-T24). Pure and unit-tested (matchDisplay.test.ts), so the
// honesty rules are checked without rendering:
// - fit is a 0-100 score of how the posting lines up with the profile, NEVER a probability:
//   no percent sign, no "chance"/"likelihood" wording;
// - missing data is "Not scored" / "Unknown", never a number or "eligible";
// - eligibility is shown beside fit, never folded into it;
// - `unstated` sponsorship is "not stated", never "no sponsorship";
// - "may be closed" is never shortened to "closed".
import type {
  ConstraintStatus,
  Freshness,
  JobSource,
  OverallEligibility,
  Salary,
  SponsorshipStatus,
  WorkArrangement,
} from '../../api/jobs.ts'
import { safeHref } from '../../lib/safeContent.ts'
import { formatAge } from '../../lib/viewState.ts'

/** The one disclaimer string (P1-T24 verify: rg finds the phrase only here). */
export const FIT_DISCLAIMER =
  'Fit is not a hiring probability. It shows how this posting lines up with the profile facts you entered or confirmed.'

export const HIGH_FIT_DEFAULT = 70

export function formatScore(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return 'Not scored'
  const clamped = Math.min(100, Math.max(0, value))
  return (Math.round(clamped * 10) / 10).toFixed(1).replace(/\.0$/, '')
}

export interface FitHeadline {
  readonly label: string
  readonly detail: string
}

/**
 * List-card and detail headline. `scoredCount`/`total` describe coverage so a score built from
 * few components is visibly thin.
 */
export function fitHeadline(
  score: number | null,
  scoredCount: number,
  total: number | null,
  unavailable = false,
): FitHeadline {
  if (unavailable) return { label: 'Fit unavailable', detail: 'The match could not be computed right now.' }
  if (score === null) {
    return {
      label: 'Fit not scored',
      detail: scoredCount === 0 ? 'No component had enough profile or job data.' : 'Not enough data to score.',
    }
  }
  const coverage =
    total === null ? `${scoredCount} component${scoredCount === 1 ? '' : 's'} scored` : `${scoredCount} of ${total} components scored`
  return { label: `Fit ${formatScore(score)} / 100`, detail: coverage }
}

export const COMPONENT_LABELS: Readonly<Record<string, string>> = {
  skills: 'Skills',
  seniority: 'Seniority',
  role: 'Role',
  arrangement: 'Work arrangement',
  salary: 'Salary',
}

export function componentLabel(name: string): string {
  return COMPONENT_LABELS[name] ?? humanize(name)
}

export interface ComponentRow {
  readonly key: string
  readonly label: string
  readonly weight: string
  readonly value: string
  readonly scored: boolean
  readonly note: string
}

export function componentRow(c: {
  readonly name: string
  readonly weight: number
  readonly scored: boolean
  readonly value: number | null
  readonly note: string
}): ComponentRow {
  const scored = c.scored && c.value !== null
  return {
    key: c.name,
    label: componentLabel(c.name),
    weight: formatScore(c.weight),
    value: scored ? formatScore(c.value) : 'Not scored',
    scored,
    note: c.note,
  }
}

export const CONSTRAINT_LABELS: Readonly<Record<string, string>> = {
  location: 'Location',
  sponsorship: 'Visa sponsorship',
  language: 'Language',
}

export function constraintLabel(name: string): string {
  return CONSTRAINT_LABELS[name] ?? humanize(name)
}

export type Tone = 'ok' | 'danger' | 'warn' | 'neutral' | 'info'

export function constraintStatusDisplay(status: ConstraintStatus): { readonly label: string; readonly tone: Tone } {
  switch (status) {
    case 'eligible':
      return { label: 'Eligible', tone: 'ok' }
    case 'ineligible':
      return { label: 'Not eligible', tone: 'danger' }
    case 'not_applicable':
      return { label: 'Not applicable', tone: 'neutral' }
    case 'unknown':
      return { label: 'Unknown', tone: 'warn' }
  }
}

/** Short note shown under a not_applicable constraint so it is not mistaken for a pass. */
export function notApplicableNote(name: string): string {
  return name === 'sponsorship'
    ? 'Your profile says you do not need sponsorship, so this does not affect eligibility.'
    : 'This does not apply to your profile.'
}

export function overallEligibilityDisplay(overall: OverallEligibility | null): { readonly label: string; readonly tone: Tone } {
  switch (overall) {
    case 'eligible':
      return { label: 'Eligible', tone: 'ok' }
    case 'ineligible':
      return { label: 'Not eligible', tone: 'danger' }
    default:
      return { label: 'Eligibility unknown', tone: 'warn' }
  }
}

/**
 * Warning when fit is high but eligibility is not "eligible" (FR-MATCH-3.1, P1-T24).
 * Returns null when there is no high fit or eligibility is eligible.
 */
export function highFitWarning(
  score: number | null,
  overall: OverallEligibility | null,
  threshold = HIGH_FIT_DEFAULT,
): string | null {
  if (score === null || score < threshold) return null
  if (overall === 'ineligible') {
    return 'High fit, but at least one eligibility check says you are not eligible. Review the eligibility section before spending time on this job.'
  }
  if (overall !== 'eligible') {
    return 'High fit, but eligibility could not be confirmed from the listing and your profile. Check the unknown items below.'
  }
  return null
}

export function sponsorshipLine(status: SponsorshipStatus): string {
  switch (status) {
    case 'unstated':
      return 'Visa sponsorship: not stated in the listing.'
    case 'unknown':
      return 'Visa sponsorship: unknown.'
    case 'available':
      return 'Visa sponsorship: the listing states it is available.'
    case 'unavailable':
      return 'Visa sponsorship: the listing states it is not available.'
  }
}

export function arrangementLabel(value: WorkArrangement, countries: readonly string[]): string {
  switch (value) {
    case 'worldwide_remote':
      return 'Remote, worldwide'
    case 'country_remote':
      return countries.length > 0 ? `Remote, limited to ${countries.join(', ')}` : 'Remote, limited to countries not stated'
    case 'remote_region_unstated':
      return 'Remote, region not stated'
    case 'hybrid':
      return 'Hybrid'
    case 'onsite':
      return 'On-site'
    case 'unknown':
      return 'Work arrangement unknown'
  }
}

export interface Chip {
  readonly key: string
  readonly label: string
  readonly tone: Tone
}

/** Freshness chips: posted/fetched ages, staleness, "may be closed", "not confirmed". */
export function freshnessChips(
  input: {
    readonly postedAt: string | null
    readonly fetchedAt: string | null
    readonly freshness: Freshness
    readonly source: Pick<JobSource, 'stale' | 'lastSuccessAt' | 'name'>
  },
  now: number,
): Chip[] {
  const chips: Chip[] = []
  const posted = input.postedAt === null ? null : formatAge(input.postedAt, now)
  chips.push({ key: 'posted', label: posted === null ? 'Posted date unknown' : `Posted ${posted} ago`, tone: 'neutral' })
  const fetched = input.fetchedAt === null ? null : formatAge(input.fetchedAt, now)
  chips.push({ key: 'fetched', label: fetched === null ? 'Fetch time unknown' : `Fetched ${fetched} ago`, tone: 'neutral' })
  if (input.freshness === 'may_be_closed') chips.push({ key: 'closed', label: 'May be closed', tone: 'warn' })
  else if (input.freshness === 'stale') chips.push({ key: 'stale-job', label: 'Not confirmed recently', tone: 'warn' })
  else if (input.freshness === 'unknown') chips.push({ key: 'unconfirmed', label: 'Not confirmed', tone: 'warn' })
  if (input.source.stale) {
    const age = input.source.lastSuccessAt === null ? null : formatAge(input.source.lastSuccessAt, now)
    chips.push({
      key: 'source-stale',
      label: age === null ? `${input.source.name} updates failing` : `${input.source.name} last updated ${age} ago`,
      tone: 'warn',
    })
  }
  return chips
}

export function formatSalary(salary: Salary | null): string | null {
  if (salary === null) return null
  const { min, max, currency, period } = salary
  if (min === null && max === null) return null
  const fmt = (n: number) => n.toLocaleString('en-US', { maximumFractionDigits: 0 })
  const range = min !== null && max !== null && min !== max ? `${fmt(min)} to ${fmt(max)}` : fmt((min ?? max) as number)
  const per = period === null ? '' : ` per ${period}`
  return currency === null ? `${range}${per} (currency not stated)` : `${currency} ${range}${per}`
}

/** https-only check for links that leave the app (canonical listing, apply link). */
export function safeExternalUrl(raw: string | null): string | null {
  if (raw === null) return null
  const href = safeHref(raw)
  return href !== null && href.startsWith('https://') ? href : null
}

export function urlHost(href: string): string {
  try {
    return new URL(href).host
  } catch {
    return ''
  }
}

/**
 * Where applying would happen (D2, M-13). Phase 1 never has a user-entered employer URL on a
 * job; that arrives with applications in Phase 3.
 */
export function applyDestinationLine(applyUrl: string | null, canonicalUrl: string, sourceName: string): string {
  const apply = safeExternalUrl(applyUrl)
  if (apply !== null) return `Applying happens at the apply link provided by ${sourceName} (${urlHost(apply)}).`
  const listing = safeExternalUrl(canonicalUrl)
  if (listing !== null) return `Applying happens on the ${sourceName} listing page (${urlHost(listing)}).`
  return 'No safe application link is available for this job.'
}

export function eligibilitySummaryDisplay(summary: OverallEligibility): { readonly label: string; readonly tone: Tone } {
  return overallEligibilityDisplay(summary)
}

function humanize(name: string): string {
  const spaced = name.replace(/_/g, ' ').trim()
  return spaced === '' ? 'Unnamed' : `${spaced[0]?.toUpperCase() ?? ''}${spaced.slice(1)}`
}
