/// <reference types="node" />
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { ApiError } from '../../api/errors.ts'
import {
  DELETE_CONFIRMATION,
  deletionConfirmed,
  deletionErrorKind,
  deletionStatusCopy,
  deletionEmailCopy,
  deletionAlreadyRequestedCopy,
  exportErrorKind,
  exportFileName,
  formatDateTime,
  policyKindLabel,
  reauthCancelledMessage,
  statusAfterCheck,
  statusLinkErrorKind,
} from './privacyLogic.ts'

const err = (status: number, code: string) => new ApiError({ status, code, message: 'm', requestId: null })

test('deletion needs the exact word DELETE (no trimming, case-sensitive)', () => {
  assert.equal(DELETE_CONFIRMATION, 'DELETE')
  assert.equal(deletionConfirmed('DELETE'), true)
  for (const bad of ['', 'delete', 'Delete', ' DELETE', 'DELETE ', 'DELET', 'DELETEE']) {
    assert.equal(deletionConfirmed(bad), false, JSON.stringify(bad))
  }
})

test('export errors: re-auth, daily limit, other', () => {
  assert.equal(exportErrorKind(err(401, 'REAUTH_REQUIRED')), 'reauth')
  assert.equal(exportErrorKind(err(429, 'RATE_LIMITED')), 'rate_limited')
  assert.equal(exportErrorKind(err(500, 'INTERNAL')), 'other')
  assert.equal(exportErrorKind(err(401, 'SESSION_EXPIRED')), 'other')
})

test('deletion errors: re-auth, already requested (409), other', () => {
  assert.equal(deletionErrorKind(err(401, 'REAUTH_REQUIRED')), 'reauth')
  assert.equal(deletionErrorKind(err(409, 'CONFLICT')), 'already_requested')
  assert.equal(deletionErrorKind(err(422, 'VALIDATION_ERROR')), 'other')
})

test('status link errors: 404 and 422 read as an invalid or expired link; 429 is its own case', () => {
  assert.equal(statusLinkErrorKind(err(404, 'NOT_FOUND')), 'invalid_link')
  assert.equal(statusLinkErrorKind(err(422, 'VALIDATION_ERROR')), 'invalid_link')
  assert.equal(statusLinkErrorKind(err(429, 'RATE_LIMITED')), 'rate_limited')
  assert.equal(statusLinkErrorKind(err(0, 'NETWORK_ERROR')), 'other')
})

test('every public deletion status has distinct copy', () => {
  const statuses = ['queued', 'purging', 'completed', 'cancelled'] as const
  const titles = statuses.map((s) => deletionStatusCopy(s).title)
  assert.equal(new Set(titles).size, statuses.length)
  for (const s of statuses) assert.ok(deletionStatusCopy(s).body.length > 0, s)
  assert.match(deletionStatusCopy('completed').title, /deleted/i)
  assert.match(deletionStatusCopy('cancelled').title, /cancelled/i)
})

test('export file name carries the export date in UTC', () => {
  assert.equal(exportFileName('2026-10-13T23:30:00-02:00'), 'opportunity-os-export-2026-10-14.json')
  assert.equal(exportFileName('2026-10-13T08:00:00Z'), 'opportunity-os-export-2026-10-13.json')
  assert.equal(exportFileName('not a date'), 'opportunity-os-export.json')
})

test('dates are formatted for people, with an explicit time zone', () => {
  const text = formatDateTime('2026-10-13T09:00:05Z', 'UTC', 'en-GB')
  assert.match(text, /13/)
  assert.match(text, /2026/)
  assert.match(text, /09:00/)
  assert.match(text, /UTC/)
  assert.equal(formatDateTime('garbage', 'UTC', 'en-GB'), 'garbage')
})

test('policy kinds have readable labels; unknown kinds pass through', () => {
  assert.equal(policyKindLabel('terms'), 'Terms of Use')
  assert.equal(policyKindLabel('privacy'), 'Privacy Notice')
  assert.equal(policyKindLabel('cookie_policy'), 'cookie policy')
})

test('re-auth cancelled: each action states plainly that nothing happened', () => {
  assert.equal(reauthCancelledMessage('export'), 'Not exported: password not confirmed.')
  assert.equal(reauthCancelledMessage('delete'), 'Not deleted: password not confirmed.')
})

test('status after a check: success replaces, an invalid link clears, other errors keep the last known status', () => {
  assert.equal(statusAfterCheck(null, { ok: true, status: 'queued' }), 'queued')
  assert.equal(statusAfterCheck('queued', { ok: true, status: 'purging' }), 'purging')
  assert.equal(statusAfterCheck('queued', { ok: false, error: err(404, 'NOT_FOUND') }), null)
  assert.equal(statusAfterCheck('queued', { ok: false, error: err(422, 'VALIDATION_ERROR') }), null)
  assert.equal(statusAfterCheck('queued', { ok: false, error: err(0, 'NETWORK_ERROR') }), 'queued')
  assert.equal(statusAfterCheck('queued', { ok: false, error: err(429, 'RATE_LIMITED') }), 'queued')
})

test('deletion status-link copy follows email availability, before and after the request', () => {
  assert.match(deletionEmailCopy('available', 'before'), /We email you a private link/)
  assert.match(deletionEmailCopy('available', 'after'), /^We emailed a private link/)
  for (const when of ['before', 'after'] as const) {
    const off = deletionEmailCopy('unavailable', when)
    assert.doesNotMatch(off, /we email/i, when)
    assert.match(off, /unavailable in this environment/, when)
    const unknown = deletionEmailCopy('unknown', when)
    assert.doesNotMatch(unknown, /^We email/, when)
    assert.match(unknown, /may not arrive/, when)
  }
  assert.match(deletionAlreadyRequestedCopy('available'), /status link from the email/)
  assert.doesNotMatch(deletionAlreadyRequestedCopy('unavailable'), /from the email/)
})
