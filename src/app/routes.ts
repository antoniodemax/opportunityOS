// Route table and pure helpers for the in-house router (no router dependency; see
// docs/PROGRESS.md T13 design decisions). Route guards are UX only: all authorization is
// server-side (ARCHITECTURE 4 frontend).

export type RouteId =
  | 'briefing'
  | 'opportunities'
  | 'profile'
  | 'privacy'
  | 'admin'
  | 'sign-in'
  | 'register'
  | 'check-email'
  | 'verify-email'
  | 'forgot-password'
  | 'reset-password'
  | 'deletion-status'
  | 'job-detail'
  | 'policy'
  | 'system'
  | 'not-found'

export interface RouteDef {
  readonly id: RouteId
  readonly path: string
  readonly title: string
  /** Shown in the primary navigation, in this order. */
  readonly nav: { readonly index: string; readonly label: string } | null
  /** Development builds only (reference pages); production treats the path as not found. */
  readonly devOnly?: true
  /** Parameterised route: `path` is documentation only, this pattern decides the match. */
  readonly pattern?: RegExp
}

export const ROUTES: readonly RouteDef[] = [
  { id: 'briefing', path: '/', title: 'Briefing', nav: { index: '01', label: 'Briefing' } },
  { id: 'opportunities', path: '/opportunities', title: 'Opportunities', nav: { index: '02', label: 'Opportunities' } },
  { id: 'profile', path: '/profile', title: 'Profile', nav: { index: '03', label: 'Profile' } },
  { id: 'privacy', path: '/privacy', title: 'Privacy and data', nav: { index: '04', label: 'Privacy' } },
  { id: 'admin', path: '/admin', title: 'Administration', nav: { index: '05', label: 'Admin' } },
  { id: 'sign-in', path: '/sign-in', title: 'Sign in', nav: null },
  { id: 'register', path: '/register', title: 'Create account', nav: null },
  { id: 'check-email', path: '/check-email', title: 'Check your email', nav: null },
  { id: 'verify-email', path: '/verify-email', title: 'Verify email', nav: null },
  { id: 'forgot-password', path: '/forgot-password', title: 'Forgot password', nav: null },
  { id: 'reset-password', path: '/reset-password', title: 'Reset password', nav: null },
  // Public landing page of the emailed link /deletion-status#token=... (EP-PRIV-05).
  { id: 'deletion-status', path: '/deletion-status', title: 'Account deletion status', nav: null },
  // One URL-safe id segment (UUIDs in practice); anything else is not found.
  { id: 'job-detail', path: '/opportunities/:id', title: 'Job', nav: null, pattern: /^\/opportunities\/([A-Za-z0-9_-]{1,64})$/ },
  // Public policy documents (EP-PRIV-01 urls); kind and version are closed patterns.
  { id: 'policy', path: '/policies/:kind/:version', title: 'Policy document', nav: null, pattern: /^\/policies\/(terms|privacy)\/([0-9A-Za-z][0-9A-Za-z.-]{0,31})$/ },
  { id: 'system', path: '/system/states', title: 'Interface states', nav: null, devOnly: true },
]

export const NOT_FOUND: RouteDef = { id: 'not-found', path: '', title: 'Page not found', nav: null }

/** Normalize a pathname: collapse duplicate slashes, drop a trailing slash (except root). */
export function normalizePath(pathname: string): string {
  const collapsed = pathname.replace(/\/{2,}/g, '/')
  if (collapsed.length > 1 && collapsed.endsWith('/')) return collapsed.slice(0, -1)
  return collapsed === '' ? '/' : collapsed
}

export function matchRoute(pathname: string, { includeDevRoutes = false }: { includeDevRoutes?: boolean } = {}): RouteDef {
  const path = normalizePath(pathname)
  const route = ROUTES.find((candidate) =>
    candidate.pattern === undefined ? candidate.path === path : candidate.pattern.test(path),
  )
  if (route === undefined || (route.devOnly === true && !includeDevRoutes)) return NOT_FOUND
  return route
}

/** The id segment of /opportunities/:id, or null. */
export function jobIdFromPath(pathname: string): string | null {
  const match = /^\/opportunities\/([A-Za-z0-9_-]{1,64})$/.exec(normalizePath(pathname))
  return match?.[1] ?? null
}

/** The kind and version of /policies/:kind/:version, or null. */
export function policyFromPath(pathname: string): { kind: 'terms' | 'privacy'; version: string } | null {
  const match = /^\/policies\/(terms|privacy)\/([0-9A-Za-z][0-9A-Za-z.-]{0,31})$/.exec(normalizePath(pathname))
  if (match === null) return null
  const kind = match[1] === 'terms' ? 'terms' : 'privacy'
  return { kind, version: match[2] ?? '' }
}

export function documentTitle(route: RouteDef): string {
  return `${route.title} · Opportunity OS`
}

const PROBE_ORIGIN = 'https://app.invalid'

/**
 * Only same-origin, app-relative paths may be pushed into history. Returns the normalized
 * `pathname + search + hash` or null. Rejected: absolute URLs, protocol-relative `//host`,
 * backslashes, and whitespace or control characters anywhere (the URL parser strips tabs and
 * newlines, so `/\t/evil.example` would otherwise resolve to `//evil.example`). The final
 * check resolves the value against a probe origin and requires the origin to be unchanged.
 */
export function toInternalPath(target: string): string | null {
  if (!target.startsWith('/') || target.startsWith('//')) return null
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u0020\u007f-\u009f\\]/.test(target)) return null
  // Dot segments (literal or %2e-encoded) are refused outright: resolving them can collapse the
  // path into a protocol-relative "//host" (re-review M2).
  if (/%2e/i.test(target) || (target.split(/[?#]/, 1)[0] ?? '').split('/').some((seg) => seg === '.' || seg === '..')) {
    return null
  }
  let url: URL
  try {
    url = new URL(target, PROBE_ORIGIN)
  } catch {
    return null
  }
  if (url.origin !== PROBE_ORIGIN || url.pathname.startsWith('//')) return null
  return `${url.pathname}${url.search}${url.hash}`
}

export function isInternalPath(target: string): boolean {
  return toInternalPath(target) !== null
}
