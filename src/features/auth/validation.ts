// Client-side form validation for the auth screens (FR-AUTH-1..4). UX only: the server
// re-validates everything (API_SPEC 3) and its 422 details are merged in by apiFieldErrors.
// Pure; unit-tested in validation.test.ts.
import type { ApiError } from '../../api/errors.ts'
import type { EmailAvailability } from '../../api/meta.ts'
import type { RegistrationMode } from '../../api/meta.ts'

export const PASSWORD_MIN = 12
export const PASSWORD_MAX = 128
export const EMAIL_MAX = 254

export type FieldErrors = Readonly<Record<string, string>>

export function hasErrors(errors: FieldErrors): boolean {
  return Object.keys(errors).length > 0
}

export function normalizeEmail(value: string): string {
  return value.trim()
}

export function emailError(value: string): string | null {
  const email = normalizeEmail(value)
  if (email === '') return 'Enter your email address.'
  if (email.length > EMAIL_MAX) return `Email must be at most ${EMAIL_MAX} characters.`
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) return 'Enter an email address like name@example.com.'
  return null
}

export interface PasswordRule {
  readonly id: 'min' | 'max'
  readonly label: string
  readonly met: boolean
}

/** Live checklist shown under the password field (rules stated up front, FR-AUTH-1.2). */
export function passwordRules(password: string): PasswordRule[] {
  const length = [...password].length
  return [
    { id: 'min', label: `At least ${PASSWORD_MIN} characters`, met: length >= PASSWORD_MIN },
    { id: 'max', label: `At most ${PASSWORD_MAX} characters`, met: length <= PASSWORD_MAX },
  ]
}

export function passwordError(password: string): string | null {
  if (password === '') return 'Enter a password.'
  const unmet = passwordRules(password).find((rule) => !rule.met)
  return unmet === undefined ? null : `Password must have ${unmet.label.toLowerCase()}.`
}

const INVITE = /^[A-Za-z0-9_-]{4,128}$/

export interface RegistrationDraft {
  readonly email: string
  readonly password: string
  readonly confirmPassword: string
  readonly inviteCode: string
  readonly acceptPolicies: boolean
}

export function validateRegistration(draft: RegistrationDraft, mode: RegistrationMode): FieldErrors {
  const errors: Record<string, string> = {}
  const email = emailError(draft.email)
  if (email !== null) errors.email = email
  const password = passwordError(draft.password)
  if (password !== null) errors.password = password
  else if (draft.confirmPassword !== draft.password) errors.confirmPassword = 'The passwords do not match.'
  if (mode === 'invite_only') {
    const code = draft.inviteCode.trim()
    if (code === '') errors.inviteCode = 'Enter your invite code.'
    else if (!INVITE.test(code)) errors.inviteCode = 'Invite codes use letters, digits, "-" and "_" only.'
  }
  if (!draft.acceptPolicies) errors.acceptPolicies = 'Accept the Terms of Use and Privacy Notice to continue.'
  if (mode === 'closed') errors.form = 'Registration is closed on this server.'
  return errors
}

export function validateLogin(email: string, password: string): FieldErrors {
  const errors: Record<string, string> = {}
  if (normalizeEmail(email) === '') errors.email = 'Enter your email address.'
  if (password === '') errors.password = 'Enter your password.'
  return errors
}

export function validateEmailOnly(email: string): FieldErrors {
  const error = emailError(email)
  return error === null ? {} : { email: error }
}

export function validateNewPassword(password: string, confirmPassword: string): FieldErrors {
  const error = passwordError(password)
  if (error !== null) return { password: error }
  if (confirmPassword !== password) return { confirmPassword: 'The passwords do not match.' }
  return {}
}

/**
 * Map a 422 VALIDATION_ERROR's details onto form fields. `fieldMap` translates server field
 * names (snake_case) to form keys; unmapped details go to `form`. Messages are server text
 * (already length-capped by parseErrorEnvelope) and are rendered as text only.
 */
export function apiFieldErrors(error: ApiError, fieldMap: Readonly<Record<string, string>>): FieldErrors {
  const errors: Record<string, string> = {}
  for (const detail of error.details) {
    const key = detail.field === null ? undefined : fieldMap[detail.field]
    const message = detail.code === 'password_too_weak' ? `This password is not allowed: ${detail.message}` : detail.message
    if (key !== undefined && errors[key] === undefined) errors[key] = message
    else if (errors.form === undefined) errors.form = message
  }
  return errors
}

/** The uniform, non-enumerating copy after register / resend / forgot (API_SPEC 1.5). */
export function checkEmailCopy(kind: 'register' | 'resend' | 'forgot', emailConfigured: boolean | null): string {
  const what =
    kind === 'forgot'
      ? 'If an account exists for this email, we sent a link to reset the password.'
      : 'If this email can be registered, we sent a message with a link to verify it.'
  if (emailConfigured === false) {
    // Do not open with "we sent": with email disabled nothing is ever sent (API_SPEC EP-META-01).
    return 'Email is unavailable in this environment, so no message is sent and none will arrive. Ask the operator for help.'
  }
  if (emailConfigured === null) {
    return `${what} We could not check whether this server can send email, so the message may not arrive.`
  }
  return `${what} The link expires; check your spam folder if it does not arrive.`
}

/** Copy on the "verify your email" gate (RequireVerified), by email availability. */
export function verificationEmailCopy(email: EmailAvailability): string {
  if (email === 'available') {
    return 'We sent a verification link to the address you registered with. Open it, then sign in again (verifying signs out every session).'
  }
  if (email === 'unavailable') {
    return 'Email is unavailable in this environment, so no verification link is sent and this account cannot be verified here. Ask the operator for help.'
  }
  return 'A verification link is sent to the address you registered with, but we could not check whether this server can send email, so it may not arrive. If it does, open it, then sign in again.'
}
