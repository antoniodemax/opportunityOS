// Privacy endpoints EP-PRIV-03..06 (API_SPEC 4), hand-typed against the served contract in
// backend/app/privacy/{api,schemas}.py (generated schema BLOCKED, D-002). Bodies are untrusted.

import type { ApiClient } from './client.ts'
import { arr, DecodeError, oneOf, record, str, timestamp, type Json } from './decode.ts'

export const EXPORT_FORMAT = 'opportunity-os-export'

export interface DataExport {
  /** The whole document as received (it is what the user downloads). */
  readonly document: Json
  readonly version: number
  readonly exportedAt: string
}

/**
 * EP-PRIV-03 GET /me/export: `application/json` attachment
 * {format: "opportunity-os-export", version, exported_at, account, profile, ...}. Only the
 * envelope is checked; the sections are the user's own data. The download re-serializes the
 * parsed document (same keys and values, pretty-printed), so it is not byte-identical to the response.
 */
export function decodeExport(value: unknown): DataExport {
  const body = record(value, 'export')
  oneOf(body.format, [EXPORT_FORMAT] as const, 'export.format')
  const version = body.version
  if (typeof version !== 'number' || !Number.isInteger(version) || version < 1) {
    throw new DecodeError('export.version', 'expected a positive integer')
  }
  return { document: body, version, exportedAt: timestamp(body.exported_at, 'export.exported_at') }
}

/** Requires a verified session with a fresh re-auth (401 REAUTH_REQUIRED otherwise); R-EXPORT. */
export function exportMyData(client: ApiClient, signal?: AbortSignal): Promise<DataExport> {
  return client.get('/me/export', decodeExport, signal)
}

export interface DeletionRequested {
  readonly status: 'queued'
  /** Earliest time the purge can run (end of the grace period). */
  readonly expectedBy: string
}

/** EP-PRIV-04 202 body: {status: "queued", expected_by}. */
export function decodeDeletion(value: unknown): DeletionRequested {
  const body = record(value, 'deletion')
  return {
    status: oneOf(body.status, ['queued'] as const, 'deletion.status'),
    expectedBy: timestamp(body.expected_by, 'deletion.expected_by'),
  }
}

/**
 * EP-PRIV-04 POST /me/deletion with exactly {confirm: "DELETE"}. On success the server has
 * revoked every session and cleared the cookie in the same response.
 */
export function requestDeletion(client: ApiClient): Promise<DeletionRequested> {
  return client.request('POST', '/me/deletion', { body: { confirm: 'DELETE' }, decode: decodeDeletion })
}

export const DELETION_STATUSES = ['queued', 'purging', 'completed', 'cancelled'] as const
export type DeletionStatus = (typeof DELETION_STATUSES)[number]

/** EP-PRIV-05 200 body: {status}. The server maps its internal 'failed' to 'purging'. */
export function decodeDeletionStatus(value: unknown): { readonly status: DeletionStatus } {
  const body = record(value, 'deletion_status')
  return { status: oneOf(body.status, DELETION_STATUSES, 'deletion_status.status') }
}

/**
 * EP-PRIV-05 POST /me/deletion-status (public). The emailed token goes ONLY in the JSON body:
 * never in the path, the query or a log line. Unknown or expired tokens answer 404.
 */
export function getDeletionStatus(client: ApiClient, token: string): Promise<{ readonly status: DeletionStatus }> {
  return client.request('POST', '/me/deletion-status', {
    body: { token },
    decode: decodeDeletionStatus,
  })
}

export interface PolicyAcceptance {
  readonly kind: string
  readonly version: string
  readonly contentHash: string
  readonly acceptedAt: string
}

const KIND = /^[a-z][a-z0-9_]{0,31}$/
const VERSION = /^[0-9A-Za-z.-]{1,32}$/
const SHA256_HEX = /^[0-9a-f]{64}$/

/** EP-PRIV-06 GET /me/policy-acceptances: {items: [{kind, version, content_hash, accepted_at}]}, oldest first. */
export function decodeAcceptances(value: unknown): PolicyAcceptance[] {
  const body = record(value, 'acceptances')
  return arr(body.items, 'acceptances.items', (item, path) => {
    const row = record(item, path)
    return {
      kind: str(row.kind, `${path}.kind`, { pattern: KIND }),
      version: str(row.version, `${path}.version`, { pattern: VERSION }),
      contentHash: str(row.content_hash, `${path}.content_hash`, { pattern: SHA256_HEX }),
      acceptedAt: timestamp(row.accepted_at, `${path}.accepted_at`),
    }
  })
}

export function getPolicyAcceptances(client: ApiClient, signal?: AbortSignal): Promise<PolicyAcceptance[]> {
  return client.get('/me/policy-acceptances', decodeAcceptances, signal)
}
