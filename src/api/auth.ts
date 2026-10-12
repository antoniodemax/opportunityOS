// Auth endpoints EP-AUTH-01..09 and the policy acceptance EP-PRIV-02 (API_SPEC 3, 4).
// Hand-typed (generated schema BLOCKED, D-002). The session cookie is HttpOnly and never seen
// here; the CSRF token returned by login/session is handed to the client's memory store only.

import type { ApiClient } from './client.ts'
import { anyObject, bool, id, oneOfOr, record, str } from './decode.ts'

export type Role = 'user' | 'admin'

export interface SessionUser {
  readonly id: string
  readonly email: string
  readonly role: Role
  readonly emailVerified: boolean
}

export interface Session {
  readonly user: SessionUser
  readonly csrfToken: string
  readonly policyAcceptanceRequired: boolean
}

const CSRF = /^[A-Za-z0-9._~+/=-]{16,512}$/

function decodeUser(value: unknown, path: string, emailVerifiedFallback: boolean | null): SessionUser {
  const user = record(value, path)
  const verifiedRaw = user.email_verified ?? emailVerifiedFallback
  return {
    id: id(user.id, `${path}.id`),
    email: str(user.email, `${path}.email`, { max: 320 }),
    // Unknown roles are treated as the least privileged; the UI role is a hint only.
    role: oneOfOr(user.role, ['user', 'admin'] as const, 'user'),
    emailVerified: bool(verifiedRaw, `${path}.email_verified`),
  }
}

/** EP-AUTH-06 GET /auth/session: {user:{id,email,role,email_verified}, csrf_token, policy_acceptance_required}. */
export function decodeSession(value: unknown): Session {
  const body = record(value, 'session')
  return {
    user: decodeUser(body.user, 'session.user', null),
    csrfToken: str(body.csrf_token, 'session.csrf_token', { max: 512, pattern: CSRF }),
    policyAcceptanceRequired: bool(body.policy_acceptance_required, 'session.policy_acceptance_required'),
  }
}

/**
 * EP-AUTH-04 POST /auth/login: {user, csrf_token, email_verified, policy_acceptance_required}.
 * ASSUMPTION: `user` has the same fields as in EP-AUTH-06; `email_verified` may be top-level
 * only, so the top-level value is used when `user.email_verified` is absent.
 */
export function decodeLoginResponse(value: unknown): Session {
  const body = record(value, 'login')
  const topVerified = typeof body.email_verified === 'boolean' ? body.email_verified : null
  return {
    user: decodeUser(body.user, 'login.user', topVerified),
    csrfToken: str(body.csrf_token, 'login.csrf_token', { max: 512, pattern: CSRF }),
    policyAcceptanceRequired: bool(body.policy_acceptance_required, 'login.policy_acceptance_required'),
  }
}

export interface RegisterInput {
  readonly email: string
  readonly password: string
  readonly termsVersion: string
  readonly privacyVersion: string
  /** Required while registration mode is invite_only; omitted otherwise. */
  readonly inviteCode: string | null
}

// The 202 bodies are identical for every outcome by design (no account enumeration), so the
// UI reads nothing from them beyond "it is an object".
export async function register(client: ApiClient, input: RegisterInput): Promise<void> {
  const body: Record<string, string> = {
    email: input.email,
    password: input.password,
    terms_version: input.termsVersion,
    privacy_version: input.privacyVersion,
  }
  if (input.inviteCode !== null) body.invite_code = input.inviteCode
  await client.request('POST', '/auth/register', { body, decode: anyObject })
}

export function verifyEmail(client: ApiClient, token: string): Promise<void> {
  return client.request('POST', '/auth/verify-email', { body: { token } })
}

export async function resendVerification(client: ApiClient, email: string): Promise<void> {
  await client.request('POST', '/auth/resend-verification', { body: { email }, decode: anyObject })
}

export function login(client: ApiClient, email: string, password: string): Promise<Session> {
  return client.request('POST', '/auth/login', { body: { email, password }, decode: decodeLoginResponse })
}

export function logout(client: ApiClient): Promise<void> {
  return client.request('POST', '/auth/logout')
}

export function getSession(client: ApiClient, signal?: AbortSignal): Promise<Session> {
  return client.get('/auth/session', decodeSession, signal)
}

export async function forgotPassword(client: ApiClient, email: string): Promise<void> {
  await client.request('POST', '/auth/password/forgot', { body: { email }, decode: anyObject })
}

export function resetPassword(client: ApiClient, token: string, newPassword: string): Promise<void> {
  return client.request('POST', '/auth/password/reset', { body: { token, new_password: newPassword } })
}

export function reauth(client: ApiClient, password: string): Promise<void> {
  return client.request('POST', '/auth/reauth', { body: { password } })
}

export interface PolicyDoc {
  readonly version: string
  /** App-relative path or https URL of the rendered document; null if the server gave none. */
  readonly url: string | null
}

export interface CurrentPolicies {
  readonly terms: PolicyDoc
  readonly privacy: PolicyDoc
}

const VERSION = /^[a-z0-9][a-z0-9_.-]{0,63}$/i

function decodePolicyDoc(value: unknown, path: string): PolicyDoc {
  const doc = record(value, path)
  const url = doc.url === null || doc.url === undefined ? null : str(doc.url, `${path}.url`, { max: 2048 })
  return { version: str(doc.version, `${path}.version`, { pattern: VERSION }), url }
}

/**
 * EP-PRIV-01 GET /policies/current. ASSUMPTION (the spec lists the content, not the shape):
 * {terms:{version, url, ...}, privacy:{version, url, ...}}; extra keys are ignored.
 */
export function decodeCurrentPolicies(value: unknown): CurrentPolicies {
  const body = record(value, 'policies')
  return { terms: decodePolicyDoc(body.terms, 'terms'), privacy: decodePolicyDoc(body.privacy, 'privacy') }
}

export function getCurrentPolicies(client: ApiClient, signal?: AbortSignal): Promise<CurrentPolicies> {
  return client.get('/policies/current', decodeCurrentPolicies, signal)
}

/** EP-PRIV-02. ASSUMPTION: answers 204 (the spec says only "idempotent"). */
export function acceptPolicies(client: ApiClient, terms: string, privacy: string): Promise<void> {
  return client.request('POST', '/me/policy-acceptances', {
    body: { terms_version: terms, privacy_version: privacy },
  })
}
