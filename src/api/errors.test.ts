/// <reference types="node" />
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { CLIENT_ERROR_CODES, parseErrorEnvelope, safeRequestId, toApiError, ApiError } from './errors.ts'

test('request ids must match the backend safe pattern', () => {
  assert.equal(safeRequestId('01JABCDEFGHJKMNPQRSTVWXYZ0'), '01JABCDEFGHJKMNPQRSTVWXYZ0')
  assert.equal(safeRequestId('short'), null)
  assert.equal(safeRequestId('<img src=x onerror=alert(1)>'), null)
  assert.equal(safeRequestId('a'.repeat(65)), null)
  assert.equal(safeRequestId(42), null)
})

test('unknown or malformed codes are not trusted', () => {
  const error = parseErrorEnvelope(400, { error: { code: 'drop table; --', message: 'x' } }, null)
  assert.equal(error.code, CLIENT_ERROR_CODES.badResponse)
})

test('long messages are capped and details are filtered', () => {
  const error = parseErrorEnvelope(
    422,
    {
      error: {
        code: 'VALIDATION_ERROR',
        message: 'm'.repeat(5000),
        details: [{ field: 'a', code: 'c', message: 'ok' }, 'junk', { code: 'no_message' }, null],
      },
    },
    null,
  )
  assert.ok(error.message.length <= 501)
  assert.equal(error.details.length, 1)
})

test('empty or missing message falls back to a generic status message', () => {
  assert.equal(parseErrorEnvelope(429, { error: { code: 'RATE_LIMITED', message: '  ' } }, null).message,
    'Too many requests. Wait a moment and try again.')
  assert.equal(parseErrorEnvelope(500, null, null).message, 'The server had a problem handling this request.')
})

test('toApiError wraps unknown throwables without leaking their text', () => {
  const wrapped = toApiError(new Error('internal secret detail'))
  assert.ok(wrapped instanceof ApiError)
  assert.doesNotMatch(wrapped.message, /secret/)
})
