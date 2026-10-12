/// <reference types="node" />
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { decodeCurrentPolicies, decodeLoginResponse, decodePolicyText, decodeSession, login, register, verifyEmail } from './auth.ts'
import { createApiClient } from './client.ts'

const CSRF = 'csrf_token_value_0123456789'
const USER = { id: '3f1c2d9e-0000-4000-8000-000000000001', email: 'a@example.com', role: 'user', email_verified: true }

test('session decoder follows EP-AUTH-06', () => {
  assert.deepEqual(decodeSession({ user: USER, csrf_token: CSRF, policy_acceptance_required: false }), {
    user: { id: USER.id, email: USER.email, role: 'user', emailVerified: true },
    csrfToken: CSRF,
    policyAcceptanceRequired: false,
  })
})

test('login decoder accepts top-level email_verified (EP-AUTH-04)', () => {
  const { email_verified: _omit, ...userWithout } = USER
  void _omit
  const s = decodeLoginResponse({ user: userWithout, csrf_token: CSRF, email_verified: false, policy_acceptance_required: true })
  assert.equal(s.user.emailVerified, false)
  assert.equal(s.policyAcceptanceRequired, true)
})

test('unknown roles degrade to user; malformed bodies are rejected', () => {
  assert.equal(decodeSession({ user: { ...USER, role: 'superuser' }, csrf_token: CSRF, policy_acceptance_required: false }).user.role, 'user')
  const bad: unknown[] = [
    null,
    {},
    { user: USER, csrf_token: 'short', policy_acceptance_required: false },
    { user: { ...USER, id: '../admin' }, csrf_token: CSRF, policy_acceptance_required: false },
    { user: { ...USER, email_verified: 'yes' }, csrf_token: CSRF, policy_acceptance_required: false },
    { user: USER, csrf_token: CSRF },
  ]
  for (const body of bad) assert.throws(() => decodeSession(body), JSON.stringify(body))
})

function recordingFetch(status: number, body: unknown) {
  const calls: { url: string; init: RequestInit }[] = []
  const fetch = (async (url: string, init: RequestInit) => {
    calls.push({ url, init })
    return new Response(status === 204 ? null : JSON.stringify(body), {
      status,
      headers: status === 204 ? {} : { 'Content-Type': 'application/json' },
    })
  }) as unknown as typeof globalThis.fetch
  return { calls, fetch }
}

test('register sends invite_code only when given, and the policy versions', async () => {
  const { calls, fetch } = recordingFetch(202, { status: 'check_your_email' })
  const client = createApiClient({ fetch })
  await register(client, { email: 'a@example.com', password: 'p'.repeat(12), termsVersion: 't1', privacyVersion: 'p1', inviteCode: null })
  await register(client, { email: 'a@example.com', password: 'p'.repeat(12), termsVersion: 't1', privacyVersion: 'p1', inviteCode: 'inv-1' })
  const bodies = calls.map((c) => JSON.parse(String(c.init.body)) as Record<string, unknown>)
  assert.equal('invite_code' in (bodies[0] ?? {}), false)
  assert.equal(bodies[1]?.invite_code, 'inv-1')
  assert.equal(bodies[0]?.terms_version, 't1')
  assert.equal(calls[0]?.url, '/api/v1/auth/register')
})

test('verify-email posts the token in the JSON body, never in the URL', async () => {
  const { calls, fetch } = recordingFetch(204, null)
  const token = 'T'.repeat(43)
  await verifyEmail(createApiClient({ fetch }), token)
  assert.equal(calls[0]?.url, '/api/v1/auth/verify-email')
  assert.ok(!(calls[0]?.url ?? '').includes(token))
  assert.deepEqual(JSON.parse(String(calls[0]?.init.body)), { token })
})

test('login returns the session; the caller hands the CSRF token to memory', async () => {
  const { fetch } = recordingFetch(200, { user: USER, csrf_token: CSRF, email_verified: true, policy_acceptance_required: false })
  const client = createApiClient({ fetch })
  const session = await login(client, 'a@example.com', 'secret-password')
  client.setCsrfToken(session.csrfToken)
  assert.equal(client.hasCsrfToken(), true)
})

// Verbatim shape of backend/app/identity/api.py policies_current (PoliciesOut / PolicyOut):
// FastAPI serializes the timestamptz `effective_at` with a +00:00 offset.
const POLICIES_BODY = {
  policies: [
    { kind: 'privacy', version: '1', effective_at: '2026-10-01T00:00:00+00:00' },
    { kind: 'terms', version: '1', effective_at: '2026-10-01T00:00:00+00:00' },
  ],
}

test('current policies decoder follows the backend list shape (EP-PRIV-01)', () => {
  assert.deepEqual(decodeCurrentPolicies(POLICIES_BODY), {
    terms: { version: '1', effectiveAt: '2026-10-01T00:00:00+00:00', url: null, contentHash: null },
    privacy: { version: '1', effectiveAt: '2026-10-01T00:00:00+00:00', url: null, contentHash: null },
  })
  const withUrl = decodeCurrentPolicies({
    policies: [
      { kind: 'terms', version: '2', effective_at: '2026-11-01T00:00:00Z', url: '/legal/terms-v2' },
      { kind: 'privacy', version: '1', effective_at: '2026-10-01T00:00:00Z' },
      { kind: 'cookies', version: '1', effective_at: '2026-10-01T00:00:00Z' },
    ],
  })
  assert.equal(withUrl.terms.url, '/legal/terms-v2')
})

const HASH = 'a'.repeat(64)

test('current policies decoder reads content_hash and the SPA url (EP-PRIV-01 as served)', () => {
  const body = {
    policies: [
      { kind: 'privacy', version: '1', effective_at: '2026-10-12T00:00:00Z', content_hash: HASH, url: '/policies/privacy/1' },
      { kind: 'terms', version: '1', effective_at: '2026-10-12T00:00:00Z', content_hash: 'b'.repeat(64), url: '/policies/terms/1' },
    ],
  }
  const p = decodeCurrentPolicies(body)
  assert.deepEqual(p.privacy, { version: '1', effectiveAt: '2026-10-12T00:00:00Z', url: '/policies/privacy/1', contentHash: HASH })
  assert.equal(p.terms.url, '/policies/terms/1')
  const badHash = structuredClone(body)
  badHash.policies[0]!.content_hash = 'XYZ'
  assert.throws(() => decodeCurrentPolicies(badHash))
})

// Verbatim shape of backend/app/identity/api.py policy_document (PolicyTextOut).
const POLICY_TEXT = {
  kind: 'terms',
  version: '1',
  effective_at: '2026-10-12T00:00:00Z',
  is_current: true,
  content_hash: HASH,
  draft: true,
  text: '# Opportunity OS Terms of Use (version 1)\n\nDRAFT, not legal advice, final text blocked B-09.\n<script>x</script>',
}

test('policy text decoder keeps the text verbatim as a string and reads the draft flag (EP-PRIV-08)', () => {
  const t = decodePolicyText(POLICY_TEXT)
  assert.equal(t.kind, 'terms')
  assert.equal(t.draft, true)
  assert.equal(t.isCurrent, true)
  assert.equal(t.contentHash, HASH)
  assert.equal(t.text, POLICY_TEXT.text)
  for (const bad of [
    { ...POLICY_TEXT, kind: 'cookies' },
    { ...POLICY_TEXT, text: 7 },
    { ...POLICY_TEXT, draft: 'yes' },
    { ...POLICY_TEXT, content_hash: 'short' },
    { ...POLICY_TEXT, text: 'x'.repeat(200_001) },
  ]) {
    assert.throws(() => decodePolicyText(bad), JSON.stringify(Object.keys(bad)))
  }
})

test('current policies decoder rejects missing, duplicate or malformed documents', () => {
  const doc = (kind: string, version = '1') => ({ kind, version, effective_at: '2026-10-01T00:00:00+00:00' })
  const bad: unknown[] = [
    null,
    {},
    { terms: { version: '1' }, privacy: { version: '1' } },
    { policies: [doc('terms')] },
    { policies: [doc('terms'), doc('privacy'), doc('terms', '2')] },
    { policies: [doc('terms', 'bad version'), doc('privacy')] },
    { policies: [{ kind: 'terms', version: '1' }, doc('privacy')] },
  ]
  for (const body of bad) assert.throws(() => decodeCurrentPolicies(body), JSON.stringify(body))
})

test('the login decoder reads the full backend SessionOut body', () => {
  const s = decodeLoginResponse({
    user: { ...USER, email_verified: false },
    csrf_token: 'a'.repeat(64),
    email_verified: false,
    policy_acceptance_required: false,
  })
  assert.equal(s.user.emailVerified, false)
  assert.equal(s.csrfToken, 'a'.repeat(64))
})
