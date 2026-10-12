/// <reference types="node" />
import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  DEFAULT_FILTERS,
  filtersToApiQuery,
  filtersToSearch,
  hasNarrowingFilters,
  parseCountryList,
  parseFilters,
} from './filters.ts'

test('defaults round-trip to an empty search string', () => {
  assert.deepEqual(parseFilters(''), DEFAULT_FILTERS)
  assert.equal(filtersToSearch(DEFAULT_FILTERS), '')
})

test('a full filter set round-trips through the URL', () => {
  const search =
    '?q=rust+engineer&company=Acme&work_arrangement=worldwide_remote&work_arrangement=country_remote&country=KE&seniority=senior&has_salary=true&posted_within_days=7&source=jobicy&state=saved&include_closed=true&sort=fit_desc'
  const filters = parseFilters(search)
  assert.equal(filters.q, 'rust engineer')
  assert.deepEqual(filters.workArrangement, ['worldwide_remote', 'country_remote'])
  assert.deepEqual(parseFilters(filtersToSearch(filters)), filters)
})

test('untrusted URL values are dropped or capped', () => {
  const f = parseFilters(
    `?q=${'x'.repeat(500)}&work_arrangement=everywhere&country=kenya&country=ke&seniority=god&has_salary=maybe&posted_within_days=9999&source=..%2Fadmin&state=deleted&sort=random&evil=1`,
  )
  assert.equal(f.q.length, 200)
  assert.deepEqual(f.workArrangement, [])
  assert.deepEqual(f.country, ['KE'])
  assert.equal(f.seniority, null)
  assert.equal(f.hasSalary, null)
  assert.equal(f.postedWithinDays, null)
  assert.deepEqual(f.source, [])
  assert.equal(f.state, 'hidden_dismissed')
  assert.equal(f.sort, 'posted_desc')
  assert.equal(parseFilters('?q=a%00b%0Ac').q, 'a b c')
})

test('API query always states state and sort, clamps limit, and carries the cursor', () => {
  const q = filtersToApiQuery(DEFAULT_FILTERS, 'abc_123', 500)
  const params = new URLSearchParams(q)
  assert.equal(params.get('state'), 'hidden_dismissed')
  assert.equal(params.get('sort'), 'posted_desc')
  assert.equal(params.get('limit'), '100')
  assert.equal(params.get('cursor'), 'abc_123')
  assert.ok(q.startsWith('?'))
  // Special characters are encoded, never able to add a parameter.
  const injected = new URLSearchParams(filtersToApiQuery({ ...DEFAULT_FILTERS, q: 'a&state=all' }, null))
  assert.equal(injected.get('q'), 'a&state=all')
  assert.equal(injected.get('state'), 'hidden_dismissed')
})

test('narrowing filters choose the "nothing matches" empty state; sort alone does not', () => {
  assert.equal(hasNarrowingFilters(DEFAULT_FILTERS), false)
  assert.equal(hasNarrowingFilters({ ...DEFAULT_FILTERS, sort: 'fit_desc' }), false)
  assert.equal(hasNarrowingFilters({ ...DEFAULT_FILTERS, state: 'all' }), false)
  assert.equal(hasNarrowingFilters({ ...DEFAULT_FILTERS, q: 'go' }), true)
  assert.equal(hasNarrowingFilters({ ...DEFAULT_FILTERS, state: 'saved' }), true)
})

test('country list input', () => {
  assert.deepEqual(parseCountryList('ke, ng US;ke'), { codes: ['KE', 'NG', 'US'], invalid: [] })
  assert.deepEqual(parseCountryList('Kenya, DE').invalid, ['Kenya'])
})
