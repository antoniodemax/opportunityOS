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
}

export const ROUTES: readonly RouteDef[] = [
  { id: 'briefing', path: '/', title: 'Briefing', nav: { index: '01', label: 'Briefing' } },
  { id: 'opportunities', path: '/opportunities', title: 'Opportunities', nav: { index: '02', label: 'Opportunities' } },
  { id: 'profile', path: '/profile', title: 'Profile', nav: { index: '03', label: 'Profile' } },
  { id: 'privacy', path: '/privacy', title: 'Privacy and data', nav: { index: '04', label: 'Privacy' } },
  { id: 'admin', path: '/admin', title: 'Administration', nav: { index: '05', label: 'Admin' } },
  { id: 'sign-in', path: '/sign-in', title: 'Sign in', nav: null },
  { id: 'system', path: '/system/states', title: 'Interface states', nav: null },
]

export const NOT_FOUND: RouteDef = { id: 'not-found', path: '', title: 'Page not found', nav: null }

/** Normalize a pathname: collapse duplicate slashes, drop a trailing slash (except root). */
export function normalizePath(pathname: string): string {
  const collapsed = pathname.replace(/\/{2,}/g, '/')
  if (collapsed.length > 1 && collapsed.endsWith('/')) return collapsed.slice(0, -1)
  return collapsed === '' ? '/' : collapsed
}

export function matchRoute(pathname: string): RouteDef {
  const path = normalizePath(pathname)
  return ROUTES.find((route) => route.path === path) ?? NOT_FOUND
}

export function documentTitle(route: RouteDef): string {
  return `${route.title} · Opportunity OS`
}

/**
 * Only same-origin, app-relative paths may be pushed into history. Anything else (absolute
 * URLs, protocol-relative `//host`, `javascript:`) is refused so a crafted value can never
 * turn client-side navigation into an open redirect.
 */
export function isInternalPath(target: string): boolean {
  return target.startsWith('/') && !target.startsWith('//') && !target.includes('\\')
}
