/// <reference types="node" />
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { ApiError } from '../../api/errors.ts'
import {
  apiFieldErrors,
  checkEmailCopy,
  verificationEmailCopy,
  emailError,
  passwordError,
  passwordRules,
  validateLogin,
  validateNewPassword,
  validateRegistration,
} from './validation.ts'

const good = {
  email: 'person@example.com',
  password: 'correct horse battery',
  confirmPassword: 'correct horse battery',
  inviteCode: 'invite-123',
  acceptPolicies: true,
}

test('email validation', () => {
  assert.equal(emailError(' person@example.com '), null)
  assert.notEqual(emailError(''), null)
  assert.notEqual(emailError('no-at-sign'), null)
  assert.notEqual(emailError('a@b'), null)
  assert.notEqual(emailError(`${'a'.repeat(250)}@example.com`), null)
})

test('password rules: 12 to 128 characters, counted by code point', () => {
  assert.notEqual(passwordError('short'), null)
  assert.equal(passwordError('a'.repeat(12)), null)
  assert.equal(passwordError('a'.repeat(128)), null)
  assert.notEqual(passwordError('a'.repeat(129)), null)
  assert.notEqual(passwordError(''), null)
  // 12 emoji are 24 UTF-16 units but 12 characters.
  assert.equal(passwordRules('😀'.repeat(11)).find((r) => r.id === 'min')?.met, false)
  assert.equal(passwordRules('😀'.repeat(12)).find((r) => r.id === 'min')?.met, true)
})

test('registration: invite code required only in invite_only mode', () => {
  assert.deepEqual(validateRegistration(good, 'invite_only'), {})
  assert.ok('inviteCode' in validateRegistration({ ...good, inviteCode: '' }, 'invite_only'))
  assert.ok('inviteCode' in validateRegistration({ ...good, inviteCode: 'bad code!' }, 'invite_only'))
  assert.deepEqual(validateRegistration({ ...good, inviteCode: '' }, 'open'), {})
  assert.ok('form' in validateRegistration(good, 'closed'))
})

test('registration: policies must be accepted and passwords must match', () => {
  assert.ok('acceptPolicies' in validateRegistration({ ...good, acceptPolicies: false }, 'open'))
  assert.ok('confirmPassword' in validateRegistration({ ...good, confirmPassword: 'different value!' }, 'open'))
  assert.ok('password' in validateRegistration({ ...good, password: 'x', confirmPassword: 'x' }, 'open'))
})

test('login and reset validation', () => {
  assert.deepEqual(validateLogin('a@example.com', 'x'), {})
  assert.deepEqual(Object.keys(validateLogin(' ', '')).sort(), ['email', 'password'])
  assert.deepEqual(validateNewPassword('a'.repeat(12), 'a'.repeat(12)), {})
  assert.ok('confirmPassword' in validateNewPassword('a'.repeat(12), 'b'.repeat(12)))
})

test('422 details map onto fields; unmapped ones go to the form', () => {
  const error = new ApiError({
    status: 422,
    code: 'VALIDATION_ERROR',
    message: 'Invalid',
    requestId: 'req_12345678',
    details: [
      { field: 'password', code: 'password_too_weak', message: 'on the common list' },
      { field: 'terms_version', code: 'mismatch', message: 'Policy changed' },
    ],
  })
  const mapped = apiFieldErrors(error, { password: 'password' })
  assert.match(mapped.password ?? '', /not allowed: on the common list/)
  assert.equal(mapped.form, 'Policy changed')
})

test('check-email copy never confirms that an account exists and reflects email capability', () => {
  for (const kind of ['register', 'resend', 'forgot'] as const) {
    for (const configured of [true, false, null]) {
      const copy = checkEmailCopy(kind, configured)
      if (configured === false) {
        // EMAIL_ADAPTER=disabled: never claim a message was sent (API_SPEC EP-META-01).
        assert.doesNotMatch(copy, /we sent|we emailed|was sent to/i)
        assert.match(copy, /unavailable in this environment/)
      } else {
        assert.match(copy, /^If /)
      }
      assert.doesNotMatch(copy, /account (was|has been) created|we found|no account/i)
    }
  }
  assert.match(checkEmailCopy('register', false), /no message (is|was) sent/i)
  assert.match(checkEmailCopy('register', null), /could not check/)
})

test('verification-required copy follows email availability (never claims sending when disabled)', () => {
  assert.match(verificationEmailCopy('available'), /^We sent a verification link/)
  const off = verificationEmailCopy('unavailable')
  assert.doesNotMatch(off, /we sent/i)
  assert.match(off, /unavailable in this environment/)
  const unknown = verificationEmailCopy('unknown')
  assert.doesNotMatch(unknown, /^We sent/)
  assert.match(unknown, /may not arrive/)
})
