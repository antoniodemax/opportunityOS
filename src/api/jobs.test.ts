/// <reference types="node" />
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createApiClient } from './client.ts'
import { decodeJobDetail, decodeJobListPage, decodeMatch, putJobState, reportJob } from './jobs.ts'

// Shape from API_SPEC 6.1. Synthetic test input only; never shipped in the bundle.
const ITEM = {
  id: '3f1c2d9e-0000-4000-8000-000000000001',
  title: 'Backend Engineer',
  company: 'Example Co',
  locations: ['Nairobi, Kenya'],
  work_arrangement: 'country_remote',
  country_restrictions: ['KE'],
  posted_at: '2026-10-10T08:00:00Z',
  fetched_at: '2026-10-12T08:00:00Z',
  freshness: 'fresh',
  source: { key: 'jobicy', name: 'Jobicy', attribution_text: 'Jobs provided by Jobicy', last_success_at: '2026-10-12T08:00:00Z', stale: false },
  canonical_url: 'https://jobicy.com/jobs/1',
  salary: null,
  sponsorship_status: 'unstated',
  state: { saved: false, dismissed: false },
  fit: { score: 71.5, algo_version: 'fit-1', scored_components: 4, unscored: ['salary'] },
  eligibility_summary: 'unknown',
}

test('list page decodes API_SPEC 6.1 items', () => {
  const page = decodeJobListPage({ items: [ITEM], next_cursor: 'abc', approx_total: 1 })
  assert.equal(page.items.length, 1)
  assert.equal(page.rejectedCount, 0)
  const item = page.items[0]
  assert.equal(item?.fit?.score, 71.5)
  assert.equal(item?.fit?.scoredCount, 4)
  assert.equal(item?.source.attributionText, 'Jobs provided by Jobicy')
  assert.equal(page.nextCursor, 'abc')
  assert.equal(page.partial, false)
})

test('an item without attribution or canonical URL is rejected and counted, not shown', () => {
  const noAttribution = { ...ITEM, source: { ...ITEM.source, attribution_text: '' } }
  const { canonical_url: _c, ...noCanonical } = ITEM
  void _c
  const page = decodeJobListPage({ items: [ITEM, noAttribution, noCanonical, 'junk'], next_cursor: null })
  assert.equal(page.items.length, 1)
  assert.equal(page.rejectedCount, 3)
})

test('partial failure, fit_error and string scores (engine serialization)', () => {
  const page = decodeJobListPage({
    items: [{ ...ITEM, fit: null, fit_error: 'unavailable' }, { ...ITEM, fit: { ...ITEM.fit, score: '64.0', scored_components: ['skills', 'role'] } }],
    next_cursor: null,
    partial: true,
    sort_note: 'fit ranking limited to top 500 matches of filters',
  })
  assert.equal(page.partial, true)
  assert.equal(page.items[0]?.fitUnavailable, true)
  assert.equal(page.items[1]?.fit?.score, 64)
  assert.equal(page.items[1]?.fit?.scoredCount, 2)
  assert.match(page.sortNote ?? '', /500/)
})

test('unknown enum values fall back to unknown, not to a confident value', () => {
  const item = decodeJobListPage({
    items: [{ ...ITEM, work_arrangement: 'mars', freshness: 'closed', sponsorship_status: 'yes', eligibility_summary: 'not_applicable' }],
    next_cursor: null,
  }).items[0]
  assert.equal(item?.workArrangement, 'unknown')
  assert.equal(item?.freshness, 'unknown')
  assert.equal(item?.sponsorshipStatus, 'unknown')
  assert.equal(item?.eligibilitySummary, 'unknown')
})

test('a tampered cursor value is rejected', () => {
  assert.throws(() => decodeJobListPage({ items: [], next_cursor: 'a&state=all' }))
})

// Shape from backend/app/matching/engine.py MatchResult.to_dict().
const ENGINE_MATCH = {
  algo_version: 'fit-1',
  profile_revision: 3,
  fit: {
    score: '58.3',
    high_fit: false,
    high_fit_threshold: '70',
    scored_components: ['skills', 'arrangement'],
    components: [
      { name: 'skills', weight: 40, scored: true, value: '50.0', matched: ['python'], missing: [], evidence: [{ source: 'description', quote: 'Python', span: [0, 6], url: null }], note: '' },
      { name: 'salary', weight: 10, scored: false, value: null, matched: [], missing: [], evidence: [], note: 'no salary' },
    ],
  },
  eligibility: {
    overall: 'eligible',
    constraints: [
      { name: 'location', status: 'eligible', evidence: [], note: '' },
      { name: 'sponsorship', status: 'not_applicable', evidence: [], note: 'sponsorship not needed' },
    ],
  },
  high_fit_ineligible: false,
}

test('match decoder: engine shape, not_applicable kept, not-scored stays null', () => {
  const m = decodeMatch(ENGINE_MATCH)
  assert.equal(m.algoVersion, 'fit-1')
  assert.equal(m.profileRevision, 3)
  assert.equal(m.fit?.score, 58.3)
  assert.equal(m.fit?.highFitThreshold, 70)
  assert.equal(m.fit?.components[1]?.scored, false)
  assert.equal(m.fit?.components[1]?.value, null)
  assert.equal(m.eligibility?.constraints[1]?.status, 'not_applicable')
})

test('match decoder: a component claiming scored without a value is shown as not scored', () => {
  const m = decodeMatch({ ...ENGINE_MATCH, fit: { ...ENGINE_MATCH.fit, components: [{ name: 'role', weight: 20, scored: true, value: null }] } })
  assert.equal(m.fit?.components[0]?.scored, false)
  assert.throws(() => decodeMatch({ ...ENGINE_MATCH, fit: { ...ENGINE_MATCH.fit, score: 140 } }))
  assert.equal(decodeMatch({ ...ENGINE_MATCH, eligibility: { overall: 'not_applicable', constraints: [] } }).eligibility?.overall, 'unknown')
  assert.equal(decodeMatch({ fit: null, eligibility: null }).fit, null)
})

test('detail decoder: sponsorship object, apply_url null, description passed through untouched', () => {
  const tree = { blocks: [{ type: 'paragraph', children: [{ type: 'text', text: '<script>x</script>' }] }] }
  const d = decodeJobDetail({
    ...ITEM,
    ...ENGINE_MATCH,
    apply_url: null,
    sponsorship: { status: 'unstated', evidence_quote: null, evidence_url: null },
    arrangement_evidence: { source: 'jobGeo', quote: 'Kenya', span: [0, 5] },
    description_sanitized: tree,
  })
  assert.equal(d.applyUrl, null)
  assert.equal(d.sponsorship.status, 'unstated')
  assert.equal(d.arrangementEvidence[0]?.quote, 'Kenya')
  assert.equal(d.description, tree)
  assert.deepEqual(d.sources.map((s) => s.key), ['jobicy'])
  assert.equal(d.match.fit?.components.length, 2)
})

test('job state: both-true is refused client-side; id is path-encoded', async () => {
  const urls: string[] = []
  const fetch = (async (url: string) => {
    urls.push(url)
    return new Response(null, { status: 204 })
  }) as unknown as typeof globalThis.fetch
  const client = createApiClient({ fetch })
  await assert.rejects(putJobState(client, 'abc', { saved: true, dismissed: true }))
  await putJobState(client, 'a?b', { saved: true, dismissed: false })
  assert.deepEqual(urls, ['/api/v1/jobs/a%3Fb/state'])
})

// ---- Bodies exactly as backend/app/jobs/service.py builds them --------------------------
// Decimals are strings, timestamps are FastAPI's isoformat (+00:00, microseconds), list `fit`
// counts scored components, detail `fit` lists them, evidence carries the engine's `span`.

const BACKEND_SOURCE = {
  key: 'jobicy',
  name: 'Jobicy',
  attribution_text: 'Jobs provided by Jobicy',
  last_success_at: '2026-10-12T08:00:00.123456+00:00',
  stale: false,
}

const BACKEND_ITEM = {
  id: '3f1c2d9e-0000-4000-8000-000000000002',
  title: 'Platform Engineer',
  company: 'Example Co',
  locations: ['Kenya', 'Nigeria'],
  work_arrangement: 'country_remote',
  country_restrictions: ['KE', 'NG'],
  posted_at: '2026-10-10T08:00:00+00:00',
  fetched_at: '2026-10-12T08:00:00.654321+00:00',
  freshness: 'stale',
  source: BACKEND_SOURCE,
  canonical_url: 'https://jobicy.com/jobs/2',
  apply_url: null,
  salary: { min: '60000.00', max: '90000.00', currency: 'USD', period: 'year' },
  sponsorship_status: 'unstated',
  state: { saved: true, dismissed: false },
  fit: { score: '71.5', algo_version: 'fit-1', scored_components: 3, unscored: ['salary', 'seniority'] },
  eligibility_summary: 'unknown',
}

const EVIDENCE = { source: 'jobGeo', quote: 'Kenya, Nigeria', span: [0, 14], url: null }

const BACKEND_FIT = {
  score: '71.5',
  algo_version: 'fit-1',
  high_fit: true,
  high_fit_threshold: '70',
  scored_components: ['skills', 'role', 'arrangement'],
  unscored: ['salary'],
  components: [
    { name: 'skills', weight: 40, scored: true, value: '80.0', matched: ['python'], missing: ['go'], evidence: [EVIDENCE], note: '' },
    { name: 'salary', weight: 10, scored: false, value: null, matched: [], missing: [], evidence: [], note: 'No salary preference.' },
  ],
}

const BACKEND_ELIGIBILITY = {
  overall: 'unknown',
  constraints: [
    { name: 'location', status: 'eligible', evidence: [EVIDENCE], note: '' },
    { name: 'sponsorship', status: 'not_applicable', evidence: [], note: '' },
  ],
}

test('list page: backend service body (decimal strings, +00:00 timestamps, signed cursor)', () => {
  const page = decodeJobListPage({
    items: [BACKEND_ITEM, { ...BACKEND_ITEM, id: '3f1c2d9e-0000-4000-8000-000000000003', fit: null, fit_error: 'unavailable' }],
    next_cursor: 'eyJtIjoicG9zdGVkX2Rlc2MifQ.q2v1Yk4bS0aH3c3Rzx6U-w',
    approx_total: 42,
    partial: true,
  })
  assert.equal(page.rejectedCount, 0)
  const [first, second] = page.items
  assert.deepEqual(first?.salary, { min: 60000, max: 90000, currency: 'USD', period: 'year' })
  assert.equal(first?.fit?.score, 71.5)
  assert.equal(first?.fit?.scoredCount, 3)
  assert.equal(first?.state.saved, true)
  assert.equal(second?.fit, null)
  assert.equal(second?.fitUnavailable, true)
  assert.equal(page.nextCursor, 'eyJtIjoicG9zdGVkX2Rlc2MifQ.q2v1Yk4bS0aH3c3Rzx6U-w')
  assert.equal(page.approxTotal, 42)
})

test('detail: backend get_job body, including empty-span evidence and an empty description', () => {
  const detail = decodeJobDetail({
    ...BACKEND_ITEM,
    arrangement_evidence: { source: 'jobGeo', quote: '', url: null },
    description_sanitized: [],
    sources: [BACKEND_SOURCE],
    sponsorship: { status: 'unstated', evidence_quote: null, evidence_url: null },
    algo_version: 'fit-1',
    profile_revision: 3,
    fit: BACKEND_FIT,
    eligibility: BACKEND_ELIGIBILITY,
    high_fit_ineligible: false,
  })
  assert.deepEqual(detail.arrangementEvidence, [{ source: 'jobGeo', quote: '', url: null }])
  assert.deepEqual(detail.description, [])
  assert.equal(detail.match.fit?.highFitThreshold, 70)
  assert.equal(detail.match.fit?.components[0]?.value, 80)
  assert.equal(detail.match.fit?.components[1]?.value, null)
  assert.equal(detail.match.eligibility?.constraints[1]?.status, 'not_applicable')
  assert.equal(detail.match.profileRevision, 3)

  const failed = decodeJobDetail({
    ...BACKEND_ITEM,
    arrangement_evidence: null,
    description_sanitized: [],
    sources: [BACKEND_SOURCE],
    sponsorship: { status: 'unstated', evidence_quote: null, evidence_url: null },
    fit: null,
    fit_error: 'unavailable',
    eligibility: null,
  })
  assert.equal(failed.match.fit, null)
  assert.equal(failed.match.eligibility, null)
})

test('match: backend match_body', () => {
  const m = decodeMatch({
    algo_version: 'fit-1',
    profile_revision: 3,
    fit: BACKEND_FIT,
    eligibility: BACKEND_ELIGIBILITY,
    high_fit_ineligible: false,
    computed_at: '2026-10-12T08:00:00.000001+00:00',
  })
  assert.equal(m.algoVersion, 'fit-1')
  assert.equal(m.fit?.score, 71.5)
  assert.equal(m.eligibility?.overall, 'unknown')
})

test('report: POST answers 201 with the created report (service.report_job)', async () => {
  const calls: { url: string; init: RequestInit }[] = []
  const fetch = (async (url: string, init: RequestInit) => {
    calls.push({ url, init })
    return new Response(
      JSON.stringify({ id: 'r1', job_id: BACKEND_ITEM.id, reason: 'spam', status: 'open', created_at: '2026-10-12T08:00:00+00:00' }),
      { status: 201, headers: { 'Content-Type': 'application/json' } },
    )
  }) as unknown as typeof globalThis.fetch
  await reportJob(createApiClient({ fetch }), BACKEND_ITEM.id, 'spam', '  looks fake  ')
  assert.equal(calls[0]?.url, `/api/v1/jobs/${BACKEND_ITEM.id}/reports`)
  assert.deepEqual(JSON.parse(String(calls[0]?.init.body)), { reason: 'spam', note: 'looks fake' })
})
