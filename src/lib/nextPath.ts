// Return-to handling for sign-in (review note: every `next` value goes through toInternalPath
// before navigation). Pure; unit-tested in nextPath.test.ts.
import { normalizePath, toInternalPath } from '../app/routes.ts'

/** Pages that must never be a post-login destination (loops, or token pages). */
export const AUTH_PATHS: ReadonlySet<string> = new Set([
  '/sign-in',
  '/register',
  '/check-email',
  '/verify-email',
  '/forgot-password',
  '/reset-password',
])

const MAX_NEXT_LENGTH = 2048

/**
 * Turn an untrusted return-to value into a safe app path, or `fallback`.
 * - Only what toInternalPath accepts (same origin, no `//host`, no control chars, no dots).
 * - The fragment is dropped: a return-to never carries a token or anchor from elsewhere.
 * - Auth pages are refused so sign-in cannot loop or land on a token page.
 */
export function safeNextPath(raw: string | null | undefined, fallback = '/'): string {
  if (raw === null || raw === undefined || raw === '' || raw.length > MAX_NEXT_LENGTH) return fallback
  const internal = toInternalPath(raw)
  if (internal === null) return fallback
  const withoutHash = internal.split('#', 1)[0] ?? ''
  const queryAt = withoutHash.indexOf('?')
  const pathname = queryAt === -1 ? withoutHash : withoutHash.slice(0, queryAt)
  const search = queryAt === -1 ? '' : withoutHash.slice(queryAt)
  const normalized = normalizePath(pathname)
  if (AUTH_PATHS.has(normalized)) return fallback
  // Re-check the rebuilt value, so the result is always something navigate() accepts.
  return toInternalPath(`${normalized}${search}`) ?? fallback
}

/** Read `next` from a location.search string. */
export function nextFromSearch(search: string): string {
  try {
    return safeNextPath(new URLSearchParams(search).get('next'))
  } catch {
    return safeNextPath(null)
  }
}

/** Build the sign-in link that returns the user to `current` afterwards. */
export function signInHref(current: string): string {
  const next = safeNextPath(current, '')
  return next === '' || next === '/' ? '/sign-in' : `/sign-in?next=${encodeURIComponent(next)}`
}
