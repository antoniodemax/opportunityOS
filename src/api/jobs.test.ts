/// <reference types="node" />
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createApiClient } from './client.ts'
import { decodeJobDetail, decodeJobListPage, decodeMatch, putJobState } from './jobs.ts'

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
