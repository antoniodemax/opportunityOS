// EP-META-01 GET /api/v1/meta/features (API_SPEC 3.1). Hand-typed: the plan's generated
// `src/api/schema.d.ts` (openapi-typescript) is BLOCKED until D-002 approves the dev
// dependency and the backend exposes `export-openapi` (see docs/PROGRESS.md T13 evidence).
//
// The response is a UX hint, never an authorization decision: hiding the admin link or the
// registration form changes nothing the server enforces.

import type { ResourceState } from '../lib/viewState.ts'
import type { ApiClient } from './client.ts'

export type RegistrationMode = 'closed' | 'invite_only' | 'open'

export interface PolicyVersions {
  readonly terms: string
  readonly privacy: string
}

export interface MetaFeatures {
  readonly registrationMode: RegistrationMode
  /** true only when real email delivery is configured on the server. */
  readonly email: boolean
  readonly adminApi: boolean
  readonly ai: boolean
  /** Omitted by the server in production; null here means "not reported". */
  readonly ipLimits: boolean | null
  /** Added by P1-T16; null until the server reports it. */
  readonly sources: readonly string[] | null
  /** Added by P1-T21; null until the server reports it. */
  readonly policyVersions: PolicyVersions | null
}

const REGISTRATION_MODES: ReadonlySet<string> = new Set(['closed', 'invite_only', 'open'])
const SHORT_TOKEN = /^[a-z0-9][a-z0-9_.-]{0,63}$/i

function fail(why: string): never {
  throw new TypeError(`meta/features: ${why}`)
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function requireBoolean(body: Record<string, unknown>, key: string): boolean {
  const value = body[key]
  if (typeof value !== 'boolean') fail(`${key} must be a boolean`)
  return value
}

export function decodeMetaFeatures(value: unknown): MetaFeatures {
  if (!isRecord(value)) fail('body must be an object')
  const mode = value.registration_mode
  if (typeof mode !== 'string' || !REGISTRATION_MODES.has(mode)) fail('unknown registration_mode')

  let ipLimits: boolean | null = null
  if ('ip_limits' in value) ipLimits = requireBoolean(value, 'ip_limits')

  let sources: string[] | null = null
  if ('sources' in value) {
    const raw = value.sources
    if (!Array.isArray(raw) || raw.length > 50) fail('sources must be a short array')
    sources = raw.map((key) => {
      if (typeof key !== 'string' || !SHORT_TOKEN.test(key)) fail('invalid source key')
      return key
    })
  }

  let policyVersions: PolicyVersions | null = null
  if ('policy_versions' in value) {
    const raw = value.policy_versions
    if (!isRecord(raw)) fail('policy_versions must be an object')
    const { terms, privacy } = raw
    if (typeof terms !== 'string' || !SHORT_TOKEN.test(terms)) fail('invalid terms version')
    if (typeof privacy !== 'string' || !SHORT_TOKEN.test(privacy)) fail('invalid privacy version')
    policyVersions = { terms, privacy }
  }

  return {
    registrationMode: mode as RegistrationMode,
    email: requireBoolean(value, 'email'),
    adminApi: requireBoolean(value, 'admin_api'),
    ai: requireBoolean(value, 'ai'),
    ipLimits,
    sources,
    policyVersions,
  }
}

export const META_FEATURES_PATH = '/meta/features'

export function getMetaFeatures(client: ApiClient, signal?: AbortSignal): Promise<MetaFeatures> {
  return client.get(META_FEATURES_PATH, decodeMetaFeatures, signal)
}

export interface CapabilityNotice {
  readonly id: string
  readonly tone: 'info' | 'warning'
  readonly title: string
  readonly body: string
}

/**
 * Honest capability notices derived from the server's own report. Pure, so it is unit-tested;
 * the banner component only renders this list.
 */
export function capabilityNotices(features: MetaFeatures): CapabilityNotice[] {
  const notices: CapabilityNotice[] = []
  if (!features.email) {
    notices.push({
      id: 'email',
      tone: 'warning',
      title: 'Email delivery is not configured on this server',
      body: 'Verification and password-reset messages will not reach an inbox.',
    })
  }
  if (features.registrationMode === 'closed') {
    notices.push({
      id: 'registration',
      tone: 'info',
      title: 'Registration is closed',
      body: 'New accounts cannot be created on this server right now.',
    })
  } else if (features.registrationMode === 'invite_only') {
    notices.push({
      id: 'registration',
      tone: 'info',
      title: 'Invite-only access',
      body: 'Creating an account requires an invite code.',
    })
  }
  return notices
}

/**
 * Whether email can reach the user, from the features report. Only an explicit
 * `email: true` is "available"; loading or a failed check is "unknown" ("may not arrive"),
 * never "sent". `false` means EMAIL_ADAPTER=disabled or unconfigured (API_SPEC EP-META-01).
 */
export type EmailAvailability = 'available' | 'unavailable' | 'unknown'

export function emailAvailability(state: ResourceState<MetaFeatures>): EmailAvailability {
  if (state.status !== 'success') return 'unknown'
  return state.data.email ? 'available' : 'unavailable'
}
