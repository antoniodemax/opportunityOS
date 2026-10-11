/// <reference types="node" />
// FR-UX-2 state resolution (pure logic). Rendering of the five state components is a
// component test: BLOCKED until D-002 (Vitest + Testing Library) is approved.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { ApiError } from '../api/errors.ts'
import { formatAge, resolveViewState, type ResourceState, type ViewRules } from './viewState.ts'

interface Fixture {
  items: string[]
  sourceLastSuccess: string | null
  sourceStale: boolean
  failed: string[]
}

const rules: ViewRules<Fixture> = {
  isEmpty: (d) => d.items.length === 0,
  staleness: (d) => (d.sourceStale ? { lastSuccessAt: d.sourceLastSuccess } : null),
  partialFailures: (d) => d.failed.map((key) => ({ key, label: `Fit for ${key}` })),
}

const ok = (data: Fixture): ResourceState<Fixture> => ({ status: 'success', data, receivedAt: 0 })
const base: Fixture = { items: ['a'], sourceLastSuccess: null, sourceStale: false, failed: [] }

test('loading', () => {
  assert.deepEqual(resolveViewState({ status: 'loading' }, rules), { kind: 'loading' })
})

test('error carries the ApiError (message and request id) through', () => {
  const error = new ApiError({ status: 503, code: 'SERVICE_UNAVAILABLE', message: 'Down.', requestId: 'req_abcdefgh' })
  const view = resolveViewState<Fixture>({ status: 'error', error }, rules)
  assert.equal(view.kind, 'error')
  assert.equal(view.kind === 'error' && view.error.requestId, 'req_abcdefgh')
})

test('empty', () => {
  assert.deepEqual(resolveViewState(ok({ ...base, items: [] }), rules), { kind: 'empty' })
})

test('ready, fresh, complete', () => {
  const view = resolveViewState(ok(base), rules)
  assert.equal(view.kind, 'ready')
  assert.ok(view.kind === 'ready' && view.stale === null && view.partial.length === 0)
})

test('stale keeps the data and reports the last success time', () => {
  const view = resolveViewState(ok({ ...base, sourceStale: true, sourceLastSuccess: '2026-10-11T08:00:00Z' }), rules)
  assert.ok(view.kind === 'ready')
  assert.deepEqual(view.stale, { lastSuccessAt: '2026-10-11T08:00:00Z' })
  assert.deepEqual(view.data.items, ['a'])
})

test('partial failure keeps the data and lists what failed', () => {
  const view = resolveViewState(ok({ ...base, failed: ['j1', 'j2'] }), rules)
  assert.ok(view.kind === 'ready')
  assert.deepEqual(view.partial.map((p) => p.key), ['j1', 'j2'])
})

test('formatAge is honest about unknown and future timestamps', () => {
  const now = Date.parse('2026-10-11T12:00:00Z')
  assert.equal(formatAge('2026-10-11T11:59:30Z', now), 'less than a minute')
  assert.equal(formatAge('2026-10-11T11:59:00Z', now), '1 minute')
  assert.equal(formatAge('2026-10-11T09:00:00Z', now), '3 hours')
  assert.equal(formatAge('2026-10-09T12:00:00Z', now), '2 days')
  assert.equal(formatAge('not a date', now), null)
  assert.equal(formatAge('2026-10-12T12:00:00Z', now), null)
})
