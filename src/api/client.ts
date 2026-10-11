// The single API client module (ARCHITECTURE 4 frontend, API_SPEC 1).
// - Relative base `/api/v1`: same-origin via the dev proxy or the edge rewrite.
// - `credentials: 'same-origin'`: the HttpOnly `__Host-session` cookie is sent by the browser;
//   the client never sees or stores it.
// - CSRF token (API_SPEC 1.3) lives in this closure only: never in localStorage, sessionStorage,
//   cookies or any global. It is attached as `X-CSRF-Token` on unsafe methods.
// - Every non-2xx is parsed into ApiError (API_SPEC 1.5) with the request id.
// - Response bodies are untrusted: callers pass a decoder that validates the shape.

import {
  abortedError,
  ApiError,
  badResponseError,
  networkError,
  parseErrorEnvelope,
  SESSION_LOST_CODES,
} from './errors.ts'

export type HttpMethod = 'GET' | 'HEAD' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
export type Decoder<T> = (value: unknown) => T

export const API_BASE = '/api/v1'
export const CSRF_HEADER = 'X-CSRF-Token'
const UNSAFE_METHODS: ReadonlySet<HttpMethod> = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])

export function isUnsafeMethod(method: HttpMethod): boolean {
  return UNSAFE_METHODS.has(method)
}

export interface RequestOptions<T> {
  readonly body?: unknown
  readonly signal?: AbortSignal
  /** Validates the JSON body of a 2xx response. Omit only for endpoints that return 204. */
  readonly decode?: Decoder<T>
  readonly headers?: Readonly<Record<string, string>>
}

export interface ApiClientOptions {
  readonly fetch?: typeof fetch
  readonly baseUrl?: string
  /** Called once per response whose 401 code means the session is gone (API_SPEC 1.2). */
  readonly onSessionLost?: (error: ApiError) => void
}

export interface ApiClient {
  request<T>(method: HttpMethod, path: string, options?: RequestOptions<T>): Promise<T>
  get<T>(path: string, decode: Decoder<T>, signal?: AbortSignal): Promise<T>
  /** Store the token returned by POST /auth/login or GET /auth/session (memory only). */
  setCsrfToken(token: string | null): void
  hasCsrfToken(): boolean
  /** Subscribe to "session lost" (401 UNAUTHENTICATED / SESSION_EXPIRED). Returns unsubscribe. */
  onSessionLost(listener: (error: ApiError) => void): () => void
}

// Paths are fixed strings from this codebase, but guard anyway: an absolute or
// protocol-relative URL would send the session cookie's sibling headers elsewhere.
export function assertRelativePath(path: string): void {
  if (!path.startsWith('/') || path.startsWith('//') || path.includes('\\') || /[\s]/.test(path)) {
    throw new TypeError(`API path must be a relative path starting with "/": ${JSON.stringify(path)}`)
  }
  if (path.split(/[/?#]/).some((segment) => segment === '..')) {
    throw new TypeError('API path must not contain ".." segments')
  }
}

const CSRF_TOKEN_PATTERN = /^[A-Za-z0-9._~+/=-]{16,512}$/

export function createApiClient(options: ApiClientOptions = {}): ApiClient {
  const doFetch = options.fetch ?? ((input, init) => globalThis.fetch(input, init))
  const baseUrl = options.baseUrl ?? API_BASE
  let csrfToken: string | null = null
  const sessionLostListeners = new Set<(error: ApiError) => void>()
  if (options.onSessionLost !== undefined) sessionLostListeners.add(options.onSessionLost)

  async function request<T>(
    method: HttpMethod,
    path: string,
    { body, signal, decode, headers: extraHeaders }: RequestOptions<T> = {},
  ): Promise<T> {
    assertRelativePath(path)
    const headers = new Headers({ Accept: 'application/json' })
    for (const [name, value] of Object.entries(extraHeaders ?? {})) {
      if (name.toLowerCase() === CSRF_HEADER.toLowerCase()) continue // only this module sets it
      headers.set(name, value)
    }
    if (isUnsafeMethod(method) && csrfToken !== null) headers.set(CSRF_HEADER, csrfToken)

    const init: RequestInit = {
      method,
      headers,
      credentials: 'same-origin',
      cache: 'no-store',
      redirect: 'error', // the API never redirects; a redirect is a misconfiguration
      referrerPolicy: 'no-referrer',
    }
    if (body !== undefined) {
      headers.set('Content-Type', 'application/json')
      init.body = JSON.stringify(body)
    }
    if (signal !== undefined) init.signal = signal

    let response: Response
    try {
      response = await doFetch(`${baseUrl}${path}`, init)
    } catch (cause) {
      if (signal?.aborted === true || (cause instanceof Error && cause.name === 'AbortError')) {
        throw abortedError()
      }
      throw networkError()
    }

    const headerRequestId = response.headers.get('X-Request-Id')

    if (!response.ok) {
      const parsed = await readJson(response)
      const error = parseErrorEnvelope(response.status, parsed.ok ? parsed.value : undefined, headerRequestId)
      if (response.status === 401 && SESSION_LOST_CODES.has(error.code)) {
        csrfToken = null
        for (const listener of sessionLostListeners) listener(error)
      }
      throw error
    }

    if (response.status === 204 || decode === undefined) {
      return undefined as T
    }
    const parsed = await readJson(response)
    if (!parsed.ok) throw badResponseError(response.status, headerRequestId, 'not JSON')
    try {
      return decode(parsed.value)
    } catch {
      throw badResponseError(response.status, headerRequestId, 'unexpected shape')
    }
  }

  return {
    request,
    get: (path, decode, signal) =>
      request('GET', path, signal === undefined ? { decode } : { decode, signal }),
    setCsrfToken(token) {
      if (token !== null && !CSRF_TOKEN_PATTERN.test(token)) {
        throw new TypeError('Refusing a malformed CSRF token')
      }
      csrfToken = token
    },
    hasCsrfToken: () => csrfToken !== null,
    onSessionLost(listener) {
      sessionLostListeners.add(listener)
      return () => {
        sessionLostListeners.delete(listener)
      }
    },
  }
}

type JsonResult = { ok: true; value: unknown } | { ok: false }

async function readJson(response: Response): Promise<JsonResult> {
  const type = response.headers.get('Content-Type') ?? ''
  if (!/^application\/(?:[\w.+-]+\+)?json\b/i.test(type)) return { ok: false }
  try {
    return { ok: true, value: await response.json() }
  } catch {
    return { ok: false }
  }
}

// One shared instance for the app. Tests create their own with a stub fetch.
export const apiClient: ApiClient = createApiClient()
