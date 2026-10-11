// Standard error envelope (API_SPEC 1.5) parsed as UNTRUSTED input: every field is checked,
// lengths are capped, and nothing from the body is ever rendered as HTML.

export interface ApiErrorDetail {
  readonly field: string | null
  readonly code: string
  readonly message: string
}

// Codes produced by the client itself, never by the server (which uses API_SPEC 1.5 codes).
export const CLIENT_ERROR_CODES = {
  network: 'NETWORK_ERROR', // fetch rejected: offline, DNS, connection refused
  badResponse: 'BAD_RESPONSE', // non-JSON or malformed body (e.g. an HTML 502 from a proxy)
  aborted: 'ABORTED',
} as const

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly requestId: string | null
  readonly details: readonly ApiErrorDetail[]

  constructor(init: {
    status: number
    code: string
    message: string
    requestId: string | null
    details?: readonly ApiErrorDetail[]
  }) {
    super(init.message)
    this.name = 'ApiError'
    this.status = init.status
    this.code = init.code
    this.requestId = init.requestId
    this.details = init.details ?? []
  }
}

const MAX_TEXT = 500
const MAX_DETAILS = 50
// Same shape the backend accepts for X-Request-Id (backend/app/platform/ids.py).
const REQUEST_ID_PATTERN = /^[A-Za-z0-9_-]{8,64}$/
const CODE_PATTERN = /^[A-Z][A-Z0-9_]{0,63}$/

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function cleanText(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const trimmed = value.trim()
  if (trimmed.length === 0) return null
  return trimmed.length > MAX_TEXT ? `${trimmed.slice(0, MAX_TEXT)}…` : trimmed
}

export function safeRequestId(value: unknown): string | null {
  return typeof value === 'string' && REQUEST_ID_PATTERN.test(value) ? value : null
}

function genericMessage(status: number): string {
  if (status === 0) return 'The server could not be reached.'
  if (status === 401) return 'Your session is not active. Sign in again.'
  if (status === 403) return 'This action is not allowed.'
  if (status === 404) return 'Not found.'
  if (status === 429) return 'Too many requests. Wait a moment and try again.'
  if (status >= 500) return 'The server had a problem handling this request.'
  return 'The request could not be completed.'
}

function parseDetails(value: unknown): ApiErrorDetail[] {
  if (!Array.isArray(value)) return []
  const out: ApiErrorDetail[] = []
  for (const item of value.slice(0, MAX_DETAILS)) {
    if (!isRecord(item)) continue
    const code = cleanText(item.code)
    const message = cleanText(item.message)
    if (code === null || message === null) continue
    out.push({ field: cleanText(item.field), code, message })
  }
  return out
}

/**
 * Build an ApiError from a non-2xx response body (already JSON-decoded, or `undefined` when
 * the body was not JSON). `headerRequestId` is the X-Request-Id response header, used when
 * the body does not carry one (e.g. a proxy error page).
 */
export function parseErrorEnvelope(
  status: number,
  body: unknown,
  headerRequestId: string | null,
): ApiError {
  const fallbackId = safeRequestId(headerRequestId)
  const envelope = isRecord(body) && isRecord(body.error) ? body.error : null
  if (envelope === null) {
    return new ApiError({
      status,
      code: CLIENT_ERROR_CODES.badResponse,
      message: genericMessage(status),
      requestId: fallbackId,
    })
  }
  const rawCode = typeof envelope.code === 'string' ? envelope.code : ''
  return new ApiError({
    status,
    code: CODE_PATTERN.test(rawCode) ? rawCode : CLIENT_ERROR_CODES.badResponse,
    message: cleanText(envelope.message) ?? genericMessage(status),
    requestId: safeRequestId(envelope.request_id) ?? fallbackId,
    details: parseDetails(envelope.details),
  })
}

export function networkError(): ApiError {
  return new ApiError({
    status: 0,
    code: CLIENT_ERROR_CODES.network,
    message: genericMessage(0),
    requestId: null,
  })
}

export function abortedError(): ApiError {
  return new ApiError({
    status: 0,
    code: CLIENT_ERROR_CODES.aborted,
    message: 'The request was cancelled.',
    requestId: null,
  })
}

export function badResponseError(status: number, requestId: string | null, why: string): ApiError {
  return new ApiError({
    status,
    code: CLIENT_ERROR_CODES.badResponse,
    message: `The server sent an unexpected response (${why}).`,
    requestId: safeRequestId(requestId),
  })
}

export function isApiError(value: unknown): value is ApiError {
  return value instanceof ApiError
}

/** Coerce anything thrown into an ApiError so views render one error shape. */
export function toApiError(value: unknown): ApiError {
  if (value instanceof ApiError) return value
  return new ApiError({
    status: 0,
    code: 'CLIENT_ERROR',
    message: 'Something went wrong in the app.',
    requestId: null,
  })
}

// 401 codes that mean "no usable session" (API_SPEC 1.2). REAUTH_REQUIRED is NOT one of them:
// the session is still valid, the user only has to re-enter the password.
export const SESSION_LOST_CODES: ReadonlySet<string> = new Set([
  'UNAUTHENTICATED',
  'SESSION_EXPIRED',
])
