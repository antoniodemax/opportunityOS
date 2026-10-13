/// <reference types="node" />
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { consumeFragmentToken, stripFragment, type FragmentHistory, type FragmentLocation } from './fragmentToken.ts'

function fakeWindow(location: FragmentLocation) {
  const replaced: string[] = []
  const history: FragmentHistory = {
    replaceState: (_data, _unused, url) => {
      replaced.push(url)
    },
  }
  return { location, history, replaced }
}

test('consuming a fragment token returns it once and replaces (not pushes) the URL without the fragment', () => {
  const token = 'Z'.repeat(43)
  const w = fakeWindow({ pathname: '/deletion-status', search: '', hash: `#token=${token}` })
  assert.equal(consumeFragmentToken(w.location, w.history), token)
  assert.deepEqual(w.replaced, ['/deletion-status'])
  assert.ok(w.replaced.every((url) => !url.includes(token)))
})

test('the fragment is cleared even when the token is malformed, and the query is kept', () => {
  const w = fakeWindow({ pathname: '/deletion-status', search: '?a=1', hash: '#token=bad<' })
  assert.equal(consumeFragmentToken(w.location, w.history), null)
  assert.deepEqual(w.replaced, ['/deletion-status?a=1'])
})

test('no fragment: nothing is read and history is untouched', () => {
  const w = fakeWindow({ pathname: '/deletion-status', search: '', hash: '' })
  assert.equal(consumeFragmentToken(w.location, w.history), null)
  assert.deepEqual(w.replaced, [])
  stripFragment(w.location, w.history)
  assert.deepEqual(w.replaced, [])
})
