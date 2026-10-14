/// <reference types="node" />
// meta/features consumption check (P1-T13 acceptance 4).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createApiClient } from './client.ts'
import { capabilityNotices, decodeMetaFeatures, getMetaFeatures, META_FEATURES_PATH } from './meta.ts'

// Verbatim body observed from the running backend in P1-T04 (docs/PROGRESS.md T04 evidence).
const OBSERVED_DEV_BODY = { registration_mode: 'invite_only', email: false, admin_api: false, ai: false, ip_limits: false }

test('decodes the body the backend actually returns today', () => {
  assert.deepEqual(decodeMetaFeatures(OBSERVED_DEV_BODY), {
    registrationMode: 'invite_only',
    email: false,
    adminApi: false,
    ai: false,
    ipLimits: false,
    sources: null,
    policyVersions: null,
  })
})

test('production omits ip_limits; later tasks add sources and policy_versions', () => {
  const features = decodeMetaFeatures({
    registration_mode: 'closed',
    email: true,
    admin_api: false,
    ai: false,
    sources: ['jobicy'],
    policy_versions: { terms: '2026-10-01', privacy: '2026-10-01' },
  })
  assert.equal(features.ipLimits, null)
  assert.deepEqual(features.sources, ['jobicy'])
  assert.deepEqual(features.policyVersions, { terms: '2026-10-01', privacy: '2026-10-01' })
})

test('rejects bodies that do not match the contract', () => {
  const bad: unknown[] = [
    null,
    [],
    { ...OBSERVED_DEV_BODY, registration_mode: 'everyone' },
    { ...OBSERVED_DEV_BODY, email: 'false' },
    { ...OBSERVED_DEV_BODY, admin_api: undefined },
    { ...OBSERVED_DEV_BODY, sources: ['<script>'] },
    { ...OBSERVED_DEV_BODY, policy_versions: { terms: 1, privacy: '1' } },
  ]
  for (const body of bad) assert.throws(() => decodeMetaFeatures(body), TypeError, JSON.stringify(body))
})

test('email not configured produces the honest banner notice', () => {
  const notices = capabilityNotices(decodeMetaFeatures(OBSERVED_DEV_BODY))
  const email = notices.find((n) => n.id === 'email')
  assert.ok(email)
  assert.equal(email.tone, 'warning')
  assert.equal(email.title, 'Email delivery is not configured on this server')
  assert.ok(notices.some((n) => n.id === 'registration' && n.title === 'Invite-only access'))
})

test('no email notice when email is configured and registration is open', () => {
  const notices = capabilityNotices(decodeMetaFeatures({ ...OBSERVED_DEV_BODY, email: true, registration_mode: 'open' }))
  assert.deepEqual(notices, [])
})

test('getMetaFeatures calls GET /api/v1/meta/features through the client', async () => {
  const urls: string[] = []
  const client = createApiClient({
    fetch: (async (input: RequestInfo | URL) => {
      urls.push(String(input))
      return new Response(JSON.stringify(OBSERVED_DEV_BODY), { status: 200, headers: { 'Content-Type': 'application/json' } })
    }) as typeof fetch,
  })
  const features = await getMetaFeatures(client)
  assert.equal(META_FEATURES_PATH, '/meta/features')
  assert.deepEqual(urls, ['/api/v1/meta/features'])
  assert.equal(features.email, false)
})

test('email availability from the features resource: only an explicit true is "available"', async () => {
  const { emailAvailability } = await import('./meta.ts')
  const features = decodeMetaFeatures(OBSERVED_DEV_BODY)
  assert.equal(emailAvailability({ status: 'success', data: { ...features, email: true }, receivedAt: 0 }), 'available')
  assert.equal(emailAvailability({ status: 'success', data: { ...features, email: false }, receivedAt: 0 }), 'unavailable')
  assert.equal(emailAvailability({ status: 'loading' }), 'unknown')
  assert.equal(
    emailAvailability({ status: 'error', error: new (await import('./errors.ts')).ApiError({ status: 0, code: 'NETWORK_ERROR', message: 'x', requestId: null }) }),
    'unknown',
  )
})
