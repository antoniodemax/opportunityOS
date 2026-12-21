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
import { demoFetch } from '../demo/demoFetch.ts'

export type HttpMethod = 'GET' | 'HEAD' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
export type Decoder<T> = (value: unknown) => T

export const API_BASE = '/api/v1'
export const CSRF_HEADER = 'X-CSRF-Token'
const UNSAFE_METHODS: ReadonlySet<HttpMethod> = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])

export function isUnsafeMethod(method: HttpMethod): boolean {
  return UNSAFE_METHODS.has(method)
}

interface BaseRequestOptions {
  readonly body?: unknown
  readonly signal?: AbortSignal
  readonly headers?: Readonly<Record<string, string>>
}

/** Options for an endpoint with a JSON body: a decoder is mandatory (responses are untrusted). */
export interface RequestOptions<T> extends BaseRequestOptions {
  readonly decode: Decoder<T>
}

/** Options for an endpoint that answers 204 No Content: no decoder, resolves to void. */
export type NoContentOptions = BaseRequestOptions & { readonly decode?: never }

export interface ApiClientOptions {
  readonly fetch?: typeof fetch
  readonly baseUrl?: string
  /** Called once per response whose 401 code means the session is gone (API_SPEC 1.2). */
  readonly onSessionLost?: (error: ApiError) => void
  /**
   * Where a throwing session-lost listener's error goes. Default: rethrown asynchronously
   * (setTimeout), so it reaches the global error handler without breaking the request flow.
   */
  readonly reportError?: (error: unknown) => void
}

export interface ApiClient {
  /** JSON endpoint: the decoder is required by the type. */
  request<T>(method: HttpMethod, path: string, options: RequestOptions<T>): Promise<T>
  /** 204 endpoint: any other 2xx status is rejected as BAD_RESPONSE. */
  request(method: HttpMethod, path: string, options?: NoContentOptions): Promise<void>
  get<T>(path: string, decode: Decoder<T>, signal?: AbortSignal): Promise<T>
  /** Store the token returned by POST /auth/login or GET /auth/session (memory only). */
  setCsrfToken(token: string | null): void
  hasCsrfToken(): boolean
  /** Subscribe to "session lost" (401 UNAUTHENTICATED / SESSION_EXPIRED). Returns unsubscribe. */
  onSessionLost(listener: (error: ApiError) => void): () => void
}

// Paths come from this codebase (with parameters encoded by apiPath), but guard anyway: an
// absolute or protocol-relative URL, a dot segment or an encoded dot would let a crafted
// parameter reach a different endpoint than the one the caller named.
export function assertRelativePath(path: string): void {
  if (!path.startsWith('/') || path.startsWith('//') || path.includes('\\')) {
    throw new TypeError(`API path must be a relative path starting with "/": ${JSON.stringify(path)}`)
  }
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u0020\u007f-\u009f]/.test(path)) {
    throw new TypeError('API path must not contain whitespace or control characters')
  }
  if (/%2e/i.test(path)) {
    throw new TypeError('API path must not contain encoded dots')
  }
  const pathname = path.split(/[?#]/, 1)[0] ?? ''
  if (pathname.split('/').some((segment) => segment === '..' || segment === '.')) {
    throw new TypeError('API path must not contain dot segments')
  }
}

/**
 * Build an API path with every interpolated parameter passed through encodeURIComponent:
 * apiPath`/jobs/${id}/state`. A parameter can never add a segment, query or fragment.
 */
export function apiPath(strings: TemplateStringsArray, ...params: ReadonlyArray<string | number>): string {
  let out = strings[0] ?? ''
  params.forEach((param, i) => {
    out += encodeURIComponent(String(param)) + (strings[i + 1] ?? '')
  })
  assertRelativePath(out)
  return out
}

const CSRF_TOKEN_PATTERN = /^[A-Za-z0-9._~+/=-]{16,512}$/

export function createApiClient(options: ApiClientOptions = {}): ApiClient {
  const doFetch = options.fetch ?? ((input, init) => globalThis.fetch(input, init))
  const baseUrl = options.baseUrl ?? API_BASE
  let csrfToken: string | null = null
  const reportError =
    options.reportError ??
    ((error: unknown) => {
      setTimeout(() => {
        throw error
      }, 0)
    })
  const sessionLostListeners = new Set<(error: ApiError) => void>()
  if (options.onSessionLost !== undefined) sessionLostListeners.add(options.onSessionLost)

  async function request<T>(
    method: HttpMethod,
    path: string,
    { body, signal, decode, headers: extraHeaders }: BaseRequestOptions & { readonly decode?: Decoder<T> } = {},
  ): Promise<T | void> {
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
      // strict-origin, NOT no-referrer: with no-referrer some browsers send `Origin: null` on
      // unsafe methods, which the API's origin check rejects (403 CSRF_FAILED, API_SPEC 1.3).
      referrerPolicy: 'strict-origin',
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
        for (const listener of sessionLostListeners) {
          try {
            listener(error)
          } catch (listenerError) {
            reportError(listenerError)
          }
        }
      }
      throw error
    }

    if (decode === undefined) {
      if (response.status === 204) return undefined
      // A body we were not told how to validate is never handed to the caller.
      throw badResponseError(response.status, headerRequestId, 'unexpected body')
    }
    if (response.status === 204) throw badResponseError(response.status, headerRequestId, 'missing body')
    const parsed = await readJson(response)
    if (!parsed.ok) throw badResponseError(response.status, headerRequestId, 'not JSON')
    try {
      return decode(parsed.value)
    } catch {
      throw badResponseError(response.status, headerRequestId, 'unexpected shape')
    }
  }

  return {
    request: request as ApiClient['request'],
    get: <T,>(path: string, decode: Decoder<T>, signal?: AbortSignal) =>
      request<T>('GET', path, signal === undefined ? { decode } : { decode, signal }) as Promise<T>,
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
// __DEMO__ is a build-time constant (vite.config.ts): true only for the public portfolio
// build, where an in-browser mock replaces the backend. In normal builds it folds to false
// and the demo module is tree-shaken out.
const DEMO = typeof __DEMO__ !== 'undefined' && __DEMO__
export const apiClient: ApiClient = createApiClient(DEMO ? { fetch: demoFetch } : {})
