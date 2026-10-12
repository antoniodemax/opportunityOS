/// <reference types="node" />
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { nextFromSearch, safeNextPath, signInHref } from './nextPath.ts'
import { readFragmentToken } from './fragmentToken.ts'
import { jobIdFromPath, matchRoute } from '../app/routes.ts'

test('safe next paths pass through, normalized, without the fragment', () => {
  assert.equal(safeNextPath('/opportunities'), '/opportunities')
  assert.equal(safeNextPath('/opportunities?q=go&sort=fit_desc'), '/opportunities?q=go&sort=fit_desc')
  assert.equal(safeNextPath('/profile/'), '/profile')
  assert.equal(safeNextPath('/opportunities#token=abc'), '/opportunities')
})

test('hostile next values fall back (open redirect vectors)', () => {
  const bad = [
    'https://evil.example',
    '//evil.example',
    '/\\evil.example',
    '\\\\evil.example',
    'javascript:alert(1)',
    '/\t/evil.example',
    '/%2e%2e//evil.example',
    '/a/../..//evil.example',
    'evil.example',
    ' /profile',
    '/'.padEnd(3000, 'a'),
  ]
  for (const raw of bad) assert.equal(safeNextPath(raw), '/', JSON.stringify(raw.slice(0, 40)))
  assert.equal(safeNextPath(null), '/')
  assert.equal(safeNextPath(undefined, '/opportunities'), '/opportunities')
})

test('auth pages are never a return-to target (no loops, no token pages)', () => {
  for (const p of ['/sign-in', '/sign-in/', '/register', '/verify-email', '/reset-password?x=1', '/check-email', '/forgot-password']) {
    assert.equal(safeNextPath(p), '/', p)
  }
})

test('next is read from the query and re-validated', () => {
  assert.equal(nextFromSearch('?next=%2Fprofile'), '/profile')
  assert.equal(nextFromSearch('?next=https%3A%2F%2Fevil.example'), '/')
  assert.equal(nextFromSearch('?next=%2F%2Fevil.example'), '/')
  assert.equal(nextFromSearch(''), '/')
})

test('sign-in link carries an encoded, validated next', () => {
  assert.equal(signInHref('/opportunities?q=a%20b'), '/sign-in?next=%2Fopportunities%3Fq%3Da%2520b')
  // A raw space is whitespace, which toInternalPath refuses: no return-to at all.
  assert.equal(signInHref('/opportunities?q=a b'), '/sign-in')
  assert.equal(nextFromSearch(signInHref('/opportunities?q=rust').split('?')[1] ?? ''), '/opportunities?q=rust')
  assert.equal(signInHref('/'), '/sign-in')
  assert.equal(signInHref('//evil.example'), '/sign-in')
  assert.equal(signInHref('/sign-in'), '/sign-in')
})

test('fragment token: exactly one well-formed token, else null', () => {
  const token = 'A'.repeat(43)
  assert.equal(readFragmentToken(`#token=${token}`), token)
  assert.equal(readFragmentToken(`token=${token}`), token)
  assert.equal(readFragmentToken(''), null)
  assert.equal(readFragmentToken('#'), null)
  assert.equal(readFragmentToken('#token='), null)
  assert.equal(readFragmentToken('#token=short'), null)
  assert.equal(readFragmentToken(`#token=${token}&token=${token}`), null)
  assert.equal(readFragmentToken(`#token=${token}<script>`), null)
  assert.equal(readFragmentToken(`#token=${'a'.repeat(2000)}`), null)
  assert.equal(readFragmentToken(`#other=${token}`), null)
})

test('job detail route takes one safe id segment', () => {
  assert.equal(matchRoute('/opportunities/3f1c2d9e-0000-4000-8000-000000000001').id, 'job-detail')
  assert.equal(jobIdFromPath('/opportunities/abc-123/'), 'abc-123')
  assert.equal(matchRoute('/opportunities/a/b').id, 'not-found')
  assert.equal(matchRoute('/opportunities/a%2Fb').id, 'not-found')
  assert.equal(jobIdFromPath('/opportunities/a.b'), null)
  for (const p of ['/register', '/verify-email', '/reset-password', '/forgot-password', '/check-email']) {
    assert.notEqual(matchRoute(p).id, 'not-found', p)
  }
})
