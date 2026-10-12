/// <reference types="node" />
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { decodeLoginResponse, decodeSession, login, register, verifyEmail } from './auth.ts'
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
