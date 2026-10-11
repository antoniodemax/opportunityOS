/// <reference types="node" />
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { documentTitle, isInternalPath, matchRoute, normalizePath, ROUTES } from './routes.ts'

test('routes match exact paths, tolerating a trailing slash and duplicate slashes', () => {
  assert.equal(matchRoute('/').id, 'briefing')
  assert.equal(matchRoute('/opportunities/').id, 'opportunities')
  assert.equal(matchRoute('//profile').id, 'profile')
  assert.equal(matchRoute('/system/states').id, 'system')
  assert.equal(matchRoute('/nope').id, 'not-found')
  assert.equal(normalizePath(''), '/')
})

test('the five Phase 1 feature areas each have a route', () => {
  const ids = ROUTES.map((r) => r.id)
  for (const id of ['opportunities', 'profile', 'privacy', 'admin', 'sign-in'] as const) assert.ok(ids.includes(id), id)
  assert.equal(new Set(ROUTES.map((r) => r.path)).size, ROUTES.length, 'paths are unique')
})

test('only app-relative paths can be navigated to', () => {
  assert.equal(isInternalPath('/profile'), true)
  for (const bad of ['https://evil.example', '//evil.example', 'javascript:alert(1)', '/\\evil.example', 'profile']) {
    assert.equal(isInternalPath(bad), false, bad)
  }
})

test('document titles name the page and the product', () => {
  assert.equal(documentTitle(matchRoute('/profile')), 'Profile · Opportunity OS')
})
