// Auth endpoints EP-AUTH-01..09 and the policy acceptance EP-PRIV-02 (API_SPEC 3, 4).
// Hand-typed (generated schema BLOCKED, D-002). The session cookie is HttpOnly and never seen
// here; the CSRF token returned by login/session is handed to the client's memory store only.

import type { ApiClient } from './client.ts'
import { anyObject, arr, bool, DecodeError, id, oneOf, oneOfOr, record, str, timestamp, type Json } from './decode.ts'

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
 * The backend sends the same SessionOut as EP-AUTH-06 (user.email_verified and a top-level
 * copy); the top-level value is only a fallback when `user.email_verified` is absent.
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

export type PolicyKind = 'terms' | 'privacy'

export interface PolicyDoc {
  readonly version: string
  readonly effectiveAt: string
  /**
   * App-relative path (today `/policies/<kind>/<version>`, the SPA policy page) or https URL of
   * the rendered document; null when the server gives none. The UI never invents one.
   */
  readonly url: string | null
  /** Lowercase hex SHA-256 of the exact document bytes; null when the server gives none. */
  readonly contentHash: string | null
}

export interface CurrentPolicies {
  readonly terms: PolicyDoc
  readonly privacy: PolicyDoc
}

const VERSION = /^[0-9A-Za-z.-]{1,32}$/
const POLICY_KINDS = ['terms', 'privacy'] as const

const SHA256_HEX = /^[0-9a-f]{64}$/
/** Upper bound for a policy document's text (the backend caps the file at 200,000 bytes). */
export const MAX_POLICY_TEXT = 200_000

function decodePolicyDoc(doc: Json, path: string): PolicyDoc {
  const url = doc.url === null || doc.url === undefined ? null : str(doc.url, `${path}.url`, { max: 2048 })
  const contentHash =
    doc.content_hash === null || doc.content_hash === undefined
      ? null
      : str(doc.content_hash, `${path}.content_hash`, { pattern: SHA256_HEX })
  return {
    version: str(doc.version, `${path}.version`, { pattern: VERSION }),
    effectiveAt: timestamp(doc.effective_at, `${path}.effective_at`),
    url,
    contentHash,
  }
}

/**
 * EP-PRIV-01 GET /policies/current, as the backend sends it (identity/api.py policies_current):
 * {policies: [{kind: "terms"|"privacy", version, effective_at}, ...]}. Exactly one current
 * document per kind is required; unknown kinds are ignored; extra keys are ignored.
 */
export function decodeCurrentPolicies(value: unknown): CurrentPolicies {
  const body = record(value, 'policies')
  const found: Partial<Record<PolicyKind, PolicyDoc>> = {}
  arr(body.policies, 'policies.policies', (item, path) => {
    const doc = record(item, path)
    if (typeof doc.kind !== 'string' || !(POLICY_KINDS as readonly string[]).includes(doc.kind)) return null
    const kind = oneOf(doc.kind, POLICY_KINDS, `${path}.kind`)
    if (found[kind] !== undefined) throw new DecodeError(`${path}.kind`, `duplicate current ${kind} document`)
    found[kind] = decodePolicyDoc(doc, path)
    return null
  }, 20)
  const { terms, privacy } = found
  if (terms === undefined) throw new DecodeError('policies', 'no current terms document')
  if (privacy === undefined) throw new DecodeError('policies', 'no current privacy document')
  return { terms, privacy }
}

export function getCurrentPolicies(client: ApiClient, signal?: AbortSignal): Promise<CurrentPolicies> {
  return client.get('/policies/current', decodeCurrentPolicies, signal)
}

/** EP-PRIV-08 GET /policies/{kind}/{version}: the document text. Rendered as text, never HTML. */
export interface PolicyText {
  readonly kind: PolicyKind
  readonly version: string
  readonly effectiveAt: string
  readonly isCurrent: boolean
  readonly contentHash: string
  /** Server flag: the text carries the B-09 "DRAFT, not legal advice" marker. */
  readonly draft: boolean
  readonly text: string
}

export function decodePolicyText(value: unknown): PolicyText {
  const body = record(value, 'policy')
  const text = body.text
  if (typeof text !== 'string' || text.length > MAX_POLICY_TEXT) {
    throw new DecodeError('policy.text', 'missing or too long')
  }
  return {
    kind: oneOf(body.kind, POLICY_KINDS, 'policy.kind'),
    version: str(body.version, 'policy.version', { pattern: VERSION }),
    effectiveAt: timestamp(body.effective_at, 'policy.effective_at'),
    isCurrent: bool(body.is_current, 'policy.is_current'),
    contentHash: str(body.content_hash, 'policy.content_hash', { pattern: SHA256_HEX }),
    draft: bool(body.draft, 'policy.draft'),
    text,
  }
}

export function getPolicyText(
  client: ApiClient,
  kind: PolicyKind,
  version: string,
  signal?: AbortSignal,
): Promise<PolicyText> {
  // Path segment: starts alphanumeric and has no '..', so it can never walk the API path.
  if (!/^[0-9A-Za-z][0-9A-Za-z.-]{0,31}$/.test(version) || version.includes('..')) {
    return Promise.reject(new DecodeError('policy.version', 'invalid'))
  }
  return client.get(`/policies/${kind}/${version}`, decodePolicyText, signal)
}

/** EP-PRIV-02: answers 204 (identity/api.py accept_policies). */
export function acceptPolicies(client: ApiClient, terms: string, privacy: string): Promise<void> {
  return client.request('POST', '/me/policy-acceptances', {
    body: { terms_version: terms, privacy_version: privacy },
  })
}
