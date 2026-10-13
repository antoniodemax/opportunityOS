/// <reference types="node" />
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createApiClient } from './client.ts'
import {
  decodeAcceptances,
  decodeDeletion,
  decodeDeletionStatus,
  decodeExport,
  exportMyData,
  getDeletionStatus,
  getPolicyAcceptances,
  requestDeletion,
} from './privacy.ts'

function recordingFetch(status: number, body: unknown) {
  const calls: { url: string; init: RequestInit }[] = []
  const fetch = (async (url: string, init: RequestInit) => {
    calls.push({ url, init })
    return new Response(status === 204 ? null : JSON.stringify(body), {
      status,
      headers: status === 204 ? {} : { 'Content-Type': 'application/json', 'X-Request-Id': 'req-12345678' },
    })
  }) as unknown as typeof globalThis.fetch
  return { calls, fetch }
}

const EXPORT = {
  format: 'opportunity-os-export',
  version: 1,
  exported_at: '2026-10-13T08:00:00.123456+00:00',
  account: { email: 'a@example.test' },
  profile: {},
  policy_acceptances: [],
}

test('export decoder (EP-PRIV-03): keeps the whole document, checks format and version', () => {
  const doc = decodeExport(EXPORT)
  assert.equal(doc.exportedAt, EXPORT.exported_at)
  assert.equal(doc.version, 1)
  assert.deepEqual(doc.document, EXPORT)
  for (const bad of [
    null,
    [],
    { ...EXPORT, format: 'something-else' },
    { ...EXPORT, version: '1' },
    { ...EXPORT, version: 0 },
    { ...EXPORT, version: 1.5 },
    { ...EXPORT, exported_at: 'yesterday' },
  ]) {
    assert.throws(() => decodeExport(bad), JSON.stringify(bad))
  }
})

test('deletion decoder (EP-PRIV-04): status is queued and expected_by is a timestamp', () => {
  assert.deepEqual(decodeDeletion({ status: 'queued', expected_by: '2026-10-13T09:00:05Z' }), {
    status: 'queued',
    expectedBy: '2026-10-13T09:00:05Z',
  })
  assert.throws(() => decodeDeletion({ status: 'completed', expected_by: '2026-10-13T09:00:05Z' }))
  assert.throws(() => decodeDeletion({ status: 'queued' }))
  assert.throws(() => decodeDeletion({ status: 'queued', expected_by: 'soon' }))
})

test('deletion-status decoder (EP-PRIV-05): only the four public statuses', () => {
  for (const status of ['queued', 'purging', 'completed', 'cancelled'] as const) {
    assert.deepEqual(decodeDeletionStatus({ status }), { status })
  }
  // 'failed' is mapped to 'purging' by the server; anything else is a contract drift.
  for (const bad of [{ status: 'failed' }, { status: 'QUEUED' }, {}, null]) {
    assert.throws(() => decodeDeletionStatus(bad), JSON.stringify(bad))
  }
})

test('policy acceptance decoder (EP-PRIV-06)', () => {
  const hash = 'a'.repeat(64)
  const list = decodeAcceptances({
    items: [
      { kind: 'terms', version: '2026-10-01', content_hash: hash, accepted_at: '2026-10-12T10:00:00.5Z' },
      { kind: 'privacy', version: 'v2', content_hash: hash, accepted_at: '2026-10-12T10:00:00+00:00' },
    ],
  })
  assert.equal(list.length, 2)
  assert.deepEqual(list[0], { kind: 'terms', version: '2026-10-01', contentHash: hash, acceptedAt: '2026-10-12T10:00:00.5Z' })
  assert.deepEqual(decodeAcceptances({ items: [] }), [])
  assert.throws(() => decodeAcceptances({}))
  assert.throws(() => decodeAcceptances({ items: [{ kind: 'terms', version: 'v1', content_hash: 'xyz', accepted_at: '2026-10-12T10:00:00Z' }] }))
  assert.throws(() => decodeAcceptances({ items: [{ kind: '<b>', version: 'v1', content_hash: hash, accepted_at: '2026-10-12T10:00:00Z' }] }))
  assert.throws(() => decodeAcceptances({ items: [{ kind: 'terms', version: 'v1', content_hash: hash, accepted_at: 'never' }] }))
})

test('export is a GET to /me/export with no body', async () => {
  const { calls, fetch } = recordingFetch(200, EXPORT)
  const doc = await exportMyData(createApiClient({ fetch }))
  assert.equal(calls[0]?.url, '/api/v1/me/export')
  assert.equal(calls[0]?.init.method, 'GET')
  assert.equal(calls[0]?.init.body, undefined)
  assert.equal(doc.version, 1)
})

test('deletion posts exactly {confirm: "DELETE"} with the CSRF token', async () => {
  const { calls, fetch } = recordingFetch(202, { status: 'queued', expected_by: '2026-10-13T09:00:05Z' })
  const client = createApiClient({ fetch })
  client.setCsrfToken('c'.repeat(32))
  const out = await requestDeletion(client)
  assert.equal(out.expectedBy, '2026-10-13T09:00:05Z')
  assert.equal(calls[0]?.url, '/api/v1/me/deletion')
  assert.equal(calls[0]?.init.method, 'POST')
  assert.deepEqual(JSON.parse(String(calls[0]?.init.body)), { confirm: 'DELETE' })
  assert.equal(new Headers(calls[0]?.init.headers).get('X-CSRF-Token'), 'c'.repeat(32))
})

test('deletion-status posts the token in the JSON body only, never in the URL', async () => {
  const { calls, fetch } = recordingFetch(200, { status: 'purging' })
  const token = 'Tk_-'.repeat(11)
  const out = await getDeletionStatus(createApiClient({ fetch }), token)
  assert.deepEqual(out, { status: 'purging' })
  assert.equal(calls[0]?.url, '/api/v1/me/deletion-status')
  assert.ok(!(calls[0]?.url ?? '').includes(token))
  assert.equal(calls[0]?.init.method, 'POST')
  assert.deepEqual(JSON.parse(String(calls[0]?.init.body)), { token })
})

test('deletion-status: 404 surfaces as an ApiError with status 404 and the request id', async () => {
  const { fetch } = recordingFetch(404, { error: { code: 'NOT_FOUND', message: 'Not found.', request_id: 'req-abcdefgh' } })
  await assert.rejects(getDeletionStatus(createApiClient({ fetch }), 'T'.repeat(43)), (error: unknown) => {
    assert.ok(error instanceof Error)
    assert.equal((error as { status?: number }).status, 404)
    assert.equal((error as { requestId?: string }).requestId, 'req-abcdefgh')
    return true
  })
})

test('policy acceptances is a GET to /me/policy-acceptances', async () => {
  const { calls, fetch } = recordingFetch(200, { items: [] })
  assert.deepEqual(await getPolicyAcceptances(createApiClient({ fetch })), [])
  assert.equal(calls[0]?.url, '/api/v1/me/policy-acceptances')
  assert.equal(calls[0]?.init.method, 'GET')
})
