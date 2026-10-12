/// <reference types="node" />
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { CONSTRAINT_STATUSES, SPONSORSHIP_STATUSES } from '../../api/jobs.ts'
import {
  applyDestinationLine,
  arrangementLabel,
  componentRow,
  constraintStatusDisplay,
  FIT_DISCLAIMER,
  fitHeadline,
  formatSalary,
  formatScore,
  freshnessChips,
  highFitWarning,
  notApplicableNote,
  overallEligibilityDisplay,
  safeExternalUrl,
  sponsorshipLine,
} from './matchDisplay.ts'

// Wording a fit display must never use (it is not a likelihood of being hired).
const PROBABILITY_WORDING = /%|percent|probab|chance|likel/i

test('scores are 0-100 numbers with one decimal, never a percentage', () => {
  assert.equal(formatScore(71.5), '71.5')
  assert.equal(formatScore(80), '80')
  assert.equal(formatScore(66.66), '66.7')
  assert.equal(formatScore(140), '100')
  assert.equal(formatScore(null), 'Not scored')
  assert.equal(formatScore(Number.NaN), 'Not scored')
  const h = fitHeadline(71.5, 4, 5)
  assert.equal(h.label, 'Fit 71.5 / 100')
  assert.equal(h.detail, '4 of 5 components scored')
  for (const text of [h.label, h.detail]) assert.doesNotMatch(text, PROBABILITY_WORDING)
})

test('missing fit data is "not scored" or "unavailable", never a number', () => {
  assert.equal(fitHeadline(null, 0, 5).label, 'Fit not scored')
  assert.equal(fitHeadline(88, 4, null, true).label, 'Fit unavailable')
  const row = componentRow({ name: 'salary', weight: 10, scored: false, value: 55, note: 'no salary in posting' })
  assert.equal(row.value, 'Not scored')
  assert.equal(row.scored, false)
  assert.equal(componentRow({ name: 'skills', weight: 40, scored: true, value: 60, note: '' }).value, '60')
  assert.equal(componentRow({ name: 'brand_new', weight: 5, scored: true, value: 1, note: '' }).label, 'Brand new')
})

test('the disclaimer exists and itself denies being a probability', () => {
  assert.match(FIT_DISCLAIMER, /^Fit is not a hiring/)
})

test('every constraint status has a distinct label; not_applicable is neither pass nor fail', () => {
  const labels = CONSTRAINT_STATUSES.map((s) => constraintStatusDisplay(s).label)
  assert.equal(new Set(labels).size, CONSTRAINT_STATUSES.length)
  const na = constraintStatusDisplay('not_applicable')
  assert.equal(na.label, 'Not applicable')
  assert.equal(na.tone, 'neutral')
  assert.match(notApplicableNote('sponsorship'), /do not need sponsorship/)
  assert.equal(constraintStatusDisplay('unknown').label, 'Unknown')
})

test('overall eligibility: unknown or missing is never shown as eligible', () => {
  assert.equal(overallEligibilityDisplay('eligible').label, 'Eligible')
  assert.equal(overallEligibilityDisplay('unknown').label, 'Eligibility unknown')
  assert.equal(overallEligibilityDisplay(null).label, 'Eligibility unknown')
})

test('high fit with ineligible or unknown eligibility warns; eligible or low fit does not', () => {
  assert.match(highFitWarning(75, 'ineligible') ?? '', /not eligible/)
  assert.match(highFitWarning(70, 'unknown') ?? '', /could not be confirmed/)
  assert.match(highFitWarning(90, null) ?? '', /could not be confirmed/)
  assert.equal(highFitWarning(69.9, 'ineligible'), null)
  assert.equal(highFitWarning(95, 'eligible'), null)
  assert.equal(highFitWarning(null, 'ineligible'), null)
})

test('sponsorship: unstated is "not stated", never "no sponsorship"', () => {
  assert.equal(sponsorshipLine('unstated'), 'Visa sponsorship: not stated in the listing.')
  for (const s of SPONSORSHIP_STATUSES) assert.doesNotMatch(sponsorshipLine(s), /no sponsorship/i)
})

test('freshness: "may be closed" never becomes "closed"; stale source age is stated', () => {
  const now = Date.parse('2026-10-12T12:00:00Z')
  const chips = freshnessChips(
    {
      postedAt: '2026-10-10T12:00:00Z',
      fetchedAt: '2026-10-12T09:00:00Z',
      freshness: 'may_be_closed',
      source: { stale: true, lastSuccessAt: '2026-10-11T12:00:00Z', name: 'Jobicy' },
    },
    now,
  )
  const labels = chips.map((c) => c.label)
  assert.deepEqual(labels, ['Posted 2 days ago', 'Fetched 3 hours ago', 'May be closed', 'Jobicy last updated 1 day ago'])
  assert.ok(!labels.includes('Closed'))
  const unknown = freshnessChips(
    { postedAt: null, fetchedAt: 'garbage', freshness: 'unknown', source: { stale: false, lastSuccessAt: null, name: 'Jobicy' } },
    now,
  ).map((c) => c.label)
  assert.deepEqual(unknown, ['Posted date unknown', 'Fetch time unknown', 'Not confirmed'])
})

test('arrangement labels: bare remote is never worldwide', () => {
  assert.equal(arrangementLabel('remote_region_unstated', []), 'Remote, region not stated')
  assert.equal(arrangementLabel('country_remote', ['KE', 'NG']), 'Remote, limited to KE, NG')
  assert.equal(arrangementLabel('unknown', []), 'Work arrangement unknown')
})

test('external links are https only; apply destination is stated', () => {
  assert.equal(safeExternalUrl('https://jobicy.com/jobs/1'), 'https://jobicy.com/jobs/1')
  for (const bad of ['http://jobicy.com/jobs/1', 'javascript:alert(1)', 'https://user:pw@jobicy.com/', '//jobicy.com', null]) {
    assert.equal(safeExternalUrl(bad), null, String(bad))
  }
  assert.equal(
    applyDestinationLine(null, 'https://jobicy.com/jobs/1', 'Jobicy'),
    'Applying happens on the Jobicy listing page (jobicy.com).',
  )
  assert.match(applyDestinationLine('https://careers.example.com/apply', 'https://jobicy.com/jobs/1', 'Jobicy'), /careers\.example\.com/)
  assert.equal(applyDestinationLine('http://x.example', 'http://jobicy.com/1', 'Jobicy'), 'No safe application link is available for this job.')
})

test('salary formatting states missing currency instead of guessing', () => {
  assert.equal(formatSalary({ min: 80000, max: 100000, currency: 'USD', period: 'year' }), 'USD 80,000 to 100,000 per year')
  assert.equal(formatSalary({ min: 50, max: null, currency: null, period: 'hour' }), '50 per hour (currency not stated)')
  assert.equal(formatSalary({ min: null, max: null, currency: 'USD', period: null }), null)
  assert.equal(formatSalary(null), null)
})
