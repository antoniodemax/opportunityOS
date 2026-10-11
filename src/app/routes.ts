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
}

export const ROUTES: readonly RouteDef[] = [
  { id: 'briefing', path: '/', title: 'Briefing', nav: { index: '01', label: 'Briefing' } },
  { id: 'opportunities', path: '/opportunities', title: 'Opportunities', nav: { index: '02', label: 'Opportunities' } },
  { id: 'profile', path: '/profile', title: 'Profile', nav: { index: '03', label: 'Profile' } },
  { id: 'privacy', path: '/privacy', title: 'Privacy and data', nav: { index: '04', label: 'Privacy' } },
  { id: 'admin', path: '/admin', title: 'Administration', nav: { index: '05', label: 'Admin' } },
  { id: 'sign-in', path: '/sign-in', title: 'Sign in', nav: null },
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
  const route = ROUTES.find((candidate) => candidate.path === path)
  if (route === undefined || (route.devOnly === true && !includeDevRoutes)) return NOT_FOUND
  return route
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
