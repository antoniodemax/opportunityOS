// Privacy page logic (FR-PRIV-1..3 UI). Pure; unit-tested in privacyLogic.test.ts.
import type { DeletionStatus } from '../../api/privacy.ts'
import type { ApiError } from '../../api/errors.ts'
import type { EmailAvailability } from '../../api/meta.ts'
import { needsReauth } from '../auth/reauth.ts'

export const DELETE_CONFIRMATION = 'DELETE'

/** The confirmation box must hold exactly DELETE: no trimming, no case folding. */
export function deletionConfirmed(typed: string): boolean {
  return typed === DELETE_CONFIRMATION
}

export type ExportErrorKind = 'reauth' | 'rate_limited' | 'other'

export function exportErrorKind(error: ApiError): ExportErrorKind {
  if (needsReauth(error)) return 'reauth'
  if (error.status === 429) return 'rate_limited'
  return 'other'
}

export type DeletionErrorKind = 'reauth' | 'already_requested' | 'other'

export function deletionErrorKind(error: ApiError): DeletionErrorKind {
  if (needsReauth(error)) return 'reauth'
  if (error.status === 409) return 'already_requested'
  return 'other'
}

export type StatusLinkErrorKind = 'invalid_link' | 'rate_limited' | 'other'

/** EP-PRIV-05: 404 (unknown, malformed or expired) and 422 (oversized) both mean "bad link". */
export function statusLinkErrorKind(error: ApiError): StatusLinkErrorKind {
  if (error.status === 404 || error.status === 422) return 'invalid_link'
  if (error.status === 429) return 'rate_limited'
  return 'other'
}

export interface StatusCopy {
  readonly title: string
  readonly body: string
}

const STATUS_COPY: Record<DeletionStatus, StatusCopy> = {
  queued: {
    title: 'Deletion is queued',
    body: 'The request was received and every session was signed out. The account and its data are deleted after the grace period ends.',
  },
  purging: {
    title: 'Deletion is in progress',
    body: 'The account and its data are being deleted now. Check again later to see it completed.',
  },
  completed: {
    title: 'The account was deleted',
    body: 'The account and the data held for it in the database were deleted. Copies inside backups expire on the backup retention schedule.',
  },
  cancelled: {
    title: 'The deletion request was cancelled',
    body: 'This request will not be carried out. The account was not deleted by it.',
  },
}

export function deletionStatusCopy(status: DeletionStatus): StatusCopy {
  return STATUS_COPY[status]
}

/** File name for the downloaded export, dated (UTC) by the server's exported_at. */
export function exportFileName(exportedAt: string): string {
  const time = Date.parse(exportedAt)
  if (Number.isNaN(time)) return 'opportunity-os-export.json'
  return `opportunity-os-export-${new Date(time).toISOString().slice(0, 10)}.json`
}

/**
 * Human date and time with the zone named. `timeZone`/`locale` default to the browser's;
 * tests pass them explicitly. An unparseable value is shown as received.
 */
export function formatDateTime(iso: string, timeZone?: string, locale?: string): string {
  const time = Date.parse(iso)
  if (Number.isNaN(time)) return iso
  return new Intl.DateTimeFormat(locale, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
    timeZoneName: 'short',
    ...(timeZone === undefined ? {} : { timeZone }),
  }).format(time)
}

const KIND_LABELS: Readonly<Record<string, string>> = {
  terms: 'Terms of Use',
  privacy: 'Privacy Notice',
}

export function policyKindLabel(kind: string): string {
  return KIND_LABELS[kind] ?? kind.replace(/_/g, ' ')
}

/**
 * Ask the page to open the re-auth dialog, then run `retry` after the password is accepted, or
 * `cancelled` when the user closes the dialog. Ignored while another re-auth is open.
 */
export type OnReauthNeeded = (reason: string, retry: () => void, cancelled: () => void) => void

/** Shown when the user cancels the password dialog: the action did not happen. */
export function reauthCancelledMessage(action: 'export' | 'delete'): string {
  return action === 'export' ? 'Not exported: password not confirmed.' : 'Not deleted: password not confirmed.'
}

export type StatusCheckOutcome =
  | { readonly ok: true; readonly status: DeletionStatus }
  | { readonly ok: false; readonly error: ApiError }

/**
 * Status to show after a (re-)check: a success replaces it; an invalid or expired link clears
 * it (never a stale status next to "invalid link"); a transient error keeps the last known one.
 */
export function statusAfterCheck(previous: DeletionStatus | null, outcome: StatusCheckOutcome): DeletionStatus | null {
  if (outcome.ok) return outcome.status
  return statusLinkErrorKind(outcome.error) === 'invalid_link' ? null : previous
}

/** The deletion status-link sentence, before (panel) and after (confirmation) the request. */
export function deletionEmailCopy(email: EmailAvailability, when: 'before' | 'after'): string {
  if (email === 'available') {
    return when === 'before'
      ? 'We email you a private link to check the status, because you will no longer be able to sign in.'
      : 'We emailed a private link to check the status of the request. Keep that email: you can no longer sign in, so the link is the only way to see the status.'
  }
  if (email === 'unavailable') {
    return when === 'before'
      ? 'Email is unavailable in this environment, so no status link will be sent and you will not be able to follow the request after you are signed out.'
      : 'Email is unavailable in this environment, so no status link was sent. You can no longer sign in, so the status of this request cannot be checked from the app.'
  }
  return when === 'before'
    ? 'A private status link is emailed to you, but we could not check whether this server can send email, so it may not arrive.'
    : 'A private status link is emailed to you, but we could not check whether this server can send email, so it may not arrive. You can no longer sign in, so that link is the only way to see the status.'
}

export function deletionAlreadyRequestedCopy(email: EmailAvailability): string {
  return email === 'available'
    ? 'A deletion request already exists for this account. Use the status link from the email to follow it.'
    : 'A deletion request already exists for this account.'
}
