/// <reference types="node" />
import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { CurrentPolicies } from '../../api/auth.ts'
import { policyLinksAvailable, policyParagraphs } from './policies.ts'

const doc = (url: string | null) => ({ version: '1', effectiveAt: '2026-10-12T00:00:00Z', url, contentHash: null })

test('the register/accept gate opens with the server-provided SPA policy urls, and only then', () => {
  const served: CurrentPolicies = { terms: doc('/policies/terms/1'), privacy: doc('/policies/privacy/1') }
  assert.equal(policyLinksAvailable(served), true)
  assert.equal(policyLinksAvailable({ terms: doc(null), privacy: doc('/policies/privacy/1') }), false)
  assert.equal(policyLinksAvailable({ terms: doc('//evil.example/x'), privacy: doc('/policies/privacy/1') }), false)
  assert.equal(policyLinksAvailable({ terms: doc('javascript:alert(1)'), privacy: doc('/policies/privacy/1') }), false)
})

test('policy text splits into plain-text paragraphs on blank lines', () => {
  const text = '# Terms (version 1)\n\nDRAFT, not legal advice, final text blocked B-09.\n\nLine one\nline two\n\n\n<b>x</b>\n'
  assert.deepEqual(policyParagraphs(text), [
    '# Terms (version 1)',
    'DRAFT, not legal advice, final text blocked B-09.',
    'Line one\nline two',
    '<b>x</b>',
  ])
  assert.deepEqual(policyParagraphs('  \n\n  '), [])
})
