/// <reference types="node" />
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { documentTitle, isInternalPath, matchRoute, normalizePath, policyFromPath, ROUTES, toInternalPath } from './routes.ts'

test('routes match exact paths, tolerating a trailing slash and duplicate slashes', () => {
  assert.equal(matchRoute('/').id, 'briefing')
  assert.equal(matchRoute('/opportunities/').id, 'opportunities')
  assert.equal(matchRoute('//profile').id, 'profile')
  assert.equal(matchRoute('/system/states', { includeDevRoutes: true }).id, 'system')
  assert.equal(matchRoute('/nope').id, 'not-found')
  assert.equal(normalizePath(''), '/')
})

test('dev-only reference routes are not found in production builds (review nit)', () => {
  assert.equal(matchRoute('/system/states').id, 'not-found')
  assert.equal(matchRoute('/system/states', { includeDevRoutes: false }).id, 'not-found')
})

test('the five Phase 1 feature areas each have a route', () => {
  const ids = ROUTES.map((r) => r.id)
  for (const id of ['opportunities', 'profile', 'privacy', 'admin', 'sign-in'] as const) assert.ok(ids.includes(id), id)
  assert.equal(new Set(ROUTES.map((r) => r.path)).size, ROUTES.length, 'paths are unique')
})

test('only app-relative paths can be navigated to (review M2 vectors)', () => {
  assert.equal(isInternalPath('/profile'), true)
  const bad = [
    'https://evil.example',
    '//evil.example',
    'javascript:alert(1)',
    '/\\evil.example',
    '\\\\evil.example',
    'profile',
    '',
    '/\t/evil.example',
    '/\n/evil.example',
    '/\r/evil.example',
    '\t//evil.example',
    '/ /evil.example',
    '/\u0000/evil.example',
    '/\u007f/evil.example',
    '/\u0085/evil.example',
    '/\u00a0x', // NBSP is outside the control set; must still not change origin
  ]
  for (const target of bad.slice(0, -1)) assert.equal(toInternalPath(target), null, JSON.stringify(target))
  // The URL parser percent-encodes NBSP in the path; origin is unchanged so it is allowed.
  assert.equal(toInternalPath('/\u00a0x'), '/%C2%A0x')
})

test('internal paths are returned normalized (pathname + search + hash)', () => {
  assert.equal(toInternalPath('/profile'), '/profile')
  assert.equal(toInternalPath('/jobs?q=a b'.replace(' ', '%20') + '#top'), '/jobs?q=a%20b#top')
  // Dot segments are refused rather than resolved (re-review M2).
  assert.equal(toInternalPath('/a/../profile'), null)
  assert.equal(toInternalPath('/a/%2e%2e/profile'), null)
  assert.equal(toInternalPath('/x?next=//evil.example'), '/x?next=//evil.example')
})

test('document titles name the page and the product', () => {
  assert.equal(documentTitle(matchRoute('/profile')), 'Profile · Opportunity OS')
})

test('dot-segment collapse to a protocol-relative URL is refused (re-review M2)', () => {
  for (const v of ['/..//evil.com', '/.//evil.com', '/a/..//evil.com', '/x/%2e%2e//evil.com', '/%2e//evil.com', '/.%2e//evil.com/path?q#h']) {
    assert.equal(toInternalPath(v), null, v)
    assert.equal(isInternalPath(v), false, v)
  }
})

test('policy document pages: /policies/<terms|privacy>/<version> only', () => {
  assert.equal(matchRoute('/policies/terms/1').id, 'policy')
  assert.equal(matchRoute('/policies/privacy/2.0-a').id, 'policy')
  assert.deepEqual(policyFromPath('/policies/privacy/1/'), { kind: 'privacy', version: '1' })
  for (const bad of ['/policies/cookies/1', '/policies/terms', '/policies/terms/1/2', '/policies/terms/a b', '/policies/terms/%2e%2e', '/policies/terms/..', '/policies/terms/.']) {
    assert.equal(matchRoute(bad).id, 'not-found', bad)
    assert.equal(policyFromPath(bad), null, bad)
  }
})

test('deletion status page (emailed link /deletion-status#token=...) is a public, non-nav route', () => {
  const route = matchRoute('/deletion-status')
  assert.equal(route.id, 'deletion-status')
  assert.equal(route.nav, null)
  assert.equal(matchRoute('/deletion-status/').id, 'deletion-status')
  // The token never travels in the path: a path segment after it is not a route.
  assert.equal(matchRoute('/deletion-status/abc').id, 'not-found')
  assert.equal(documentTitle(route), 'Account deletion status · Opportunity OS')
})
