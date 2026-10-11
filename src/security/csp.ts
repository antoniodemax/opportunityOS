// Content-Security-Policy and security headers (P1-T13 item 6a, NFR-SEC-4, SECURITY.md section 7).
// Pure data, no DOM and no Vite APIs: imported by vite.config.ts (preview/dev headers) and by
// node:test (src/security/csp.test.ts). The production edge (Vercel template, P1-T26) must
// apply the same PRODUCTION directives; this module is the source those tests start from.

export type CspDirectives = Readonly<Record<string, readonly string[]>>

// SECURITY.md section 7, verbatim directive set. `style-src 'self'` holds because Tailwind 4
// emits a static stylesheet and the app never renders a `style` attribute (lint rule in
// eslint.config.js). In production `connect-src` additionally names https://api.<domain>
// (added by the deploy template, not here: same-origin `'self'` is all the SPA uses).
export const PRODUCTION_CSP: CspDirectives = {
  'default-src': ["'self'"],
  'script-src': ["'self'"],
  'style-src': ["'self'"],
  'img-src': ["'self'", 'data:'],
  'font-src': ["'self'"],
  'connect-src': ["'self'"],
  'object-src': ["'none'"],
  'base-uri': ["'none'"],
  'form-action': ["'self'"],
  'frame-ancestors': ["'none'"],
}

// DEV-ONLY exceptions (documented, never shipped): the Vite dev server injects an inline
// React Fast Refresh preamble <script> and injects CSS through <style> elements, and HMR uses
// a same-origin WebSocket. Only these two directives differ from production.
export const DEV_CSP: CspDirectives = {
  ...PRODUCTION_CSP,
  'script-src': ["'self'", "'unsafe-inline'"],
  'style-src': ["'self'", "'unsafe-inline'"],
}

export function serializeCsp(directives: CspDirectives): string {
  return Object.entries(directives)
    .map(([name, values]) => `${name} ${values.join(' ')}`)
    .join('; ')
}

// Headers that do not depend on the build mode. HSTS is set only by the TLS edge (staging,
// P1-T26); sending it from a plain-HTTP localhost server is meaningless.
export const COMMON_SECURITY_HEADERS: Readonly<Record<string, string>> = {
  'X-Content-Type-Options': 'nosniff',
  // strict-origin, not no-referrer: no-referrer can make browsers send `Origin: null` on
  // unsafe fetches, which the API's CSRF origin check rejects (API_SPEC 1.3).
  'Referrer-Policy': 'strict-origin',
  'Cross-Origin-Opener-Policy': 'same-origin',
  'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), payment=()',
}

export function previewHeaders(): Record<string, string> {
  return { ...COMMON_SECURITY_HEADERS, 'Content-Security-Policy': serializeCsp(PRODUCTION_CSP) }
}

export function devServerHeaders(): Record<string, string> {
  return { ...COMMON_SECURITY_HEADERS, 'Content-Security-Policy': serializeCsp(DEV_CSP) }
}
