/// <reference types="node" />
// CSP policy content (P1-T13 item 6a, NFR-SEC-4, SECURITY.md section 7). The live check
// (vite build + vite preview + a real browser) is recorded in docs/PROGRESS.md.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { DEV_CSP, devServerHeaders, PRODUCTION_CSP, previewHeaders, serializeCsp } from './csp.ts'

test('production CSP equals the SECURITY.md section 7 policy', () => {
  assert.equal(
    serializeCsp(PRODUCTION_CSP),
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; " +
      "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
  )
})

test('production CSP has no unsafe keywords, wildcards or vercel origins', () => {
  const policy = serializeCsp(PRODUCTION_CSP)
  assert.doesNotMatch(policy, /unsafe-inline|unsafe-eval|unsafe-hashes|strict-dynamic/)
  assert.doesNotMatch(policy, /\*/)
  assert.doesNotMatch(policy, /vercel/i)
  assert.doesNotMatch(policy, /\bhttps?:(?!\/\/)/, 'no bare scheme sources')
})

test('dev CSP relaxes only script-src and style-src (documented dev exceptions)', () => {
  const changed = Object.keys(DEV_CSP).filter(
    (k) => JSON.stringify(DEV_CSP[k]) !== JSON.stringify(PRODUCTION_CSP[k]),
  )
  assert.deepEqual(changed.sort(), ['script-src', 'style-src'])
  assert.doesNotMatch(serializeCsp(DEV_CSP), /unsafe-eval|\*/)
})

test('preview and dev servers send the security headers', () => {
  for (const headers of [previewHeaders(), devServerHeaders()]) {
    assert.equal(headers['X-Content-Type-Options'], 'nosniff')
    assert.equal(headers['Referrer-Policy'], 'strict-origin')
    assert.match(headers['Content-Security-Policy'] ?? '', /frame-ancestors 'none'/)
  }
  assert.equal(previewHeaders()['Content-Security-Policy'], serializeCsp(PRODUCTION_CSP))
})
