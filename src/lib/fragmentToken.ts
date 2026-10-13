// Emailed links carry one-time tokens in the URL fragment (`/verify-email#token=...`,
// `/reset-password#token=...`; API_SPEC 3 behavior notes). Browsers never send the fragment to
// a server or in Referer. The page reads it once, clears it from the address bar and history
// entry (history.replaceState), keeps it in component memory only, and posts it in a JSON body.
// Parsing and clearing live here (history injected, so node tests cover them); the React side
// is features/auth/useFragmentToken.ts.

// Server tokens are secrets.token_urlsafe(32) (43 chars); accept a bounded url-safe range.
const TOKEN = /^[A-Za-z0-9_-]{16,512}$/

/**
 * Parse `#token=<value>` from a location.hash string. Returns null for a missing, malformed or
 * duplicated token (a link with two tokens is not one we sent).
 */
export function readFragmentToken(hash: string): string | null {
  if (hash === '' || hash === '#') return null
  const body = hash.startsWith('#') ? hash.slice(1) : hash
  if (body.length > 1024) return null
  let params: URLSearchParams
  try {
    params = new URLSearchParams(body)
  } catch {
    return null
  }
  const all = params.getAll('token')
  if (all.length !== 1) return null
  const token = all[0] ?? ''
  return TOKEN.test(token) ? token : null
}

export interface FragmentLocation {
  readonly hash: string
  readonly pathname: string
  readonly search: string
}

export interface FragmentHistory {
  replaceState(data: null, unused: string, url: string): void
}

/**
 * Remove the fragment from the address bar AND the current history entry. replaceState, not
 * a push: the token must not remain reachable via Back. Parameters are `window.location` and
 * `window.history` in the browser (injected so node tests can check the exact call).
 */
export function stripFragment(location: FragmentLocation, history: FragmentHistory): void {
  if (location.hash === '') return
  history.replaceState(null, '', location.pathname + location.search)
}

/** Read `#token=` once and clear the fragment (also when the token is malformed). */
export function consumeFragmentToken(location: FragmentLocation, history: FragmentHistory): string | null {
  const token = readFragmentToken(location.hash)
  stripFragment(location, history)
  return token
}
