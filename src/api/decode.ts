// Small decoder toolkit for UNTRUSTED API bodies (API client rule: every JSON response goes
// through a decoder). Each helper throws DecodeError with a path; the client turns any throw
// into BAD_RESPONSE ("unexpected shape"), so a contract drift is shown honestly instead of
// rendering half-understood data.

export class DecodeError extends TypeError {
  constructor(path: string, why: string) {
    super(`${path}: ${why}`)
    this.name = 'DecodeError'
  }
}

export type Json = Record<string, unknown>

export function isRecord(value: unknown): value is Json {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export function record(value: unknown, path: string): Json {
  if (!isRecord(value)) throw new DecodeError(path, 'expected an object')
  return value
}

interface StringRules {
  readonly max?: number
  readonly pattern?: RegExp
  readonly allowEmpty?: boolean
}

export function str(value: unknown, path: string, rules: StringRules = {}): string {
  if (typeof value !== 'string') throw new DecodeError(path, 'expected a string')
  if (!rules.allowEmpty && value.trim().length === 0) throw new DecodeError(path, 'expected a non-empty string')
  if (value.length > (rules.max ?? 10_000)) throw new DecodeError(path, 'string too long')
  if (rules.pattern !== undefined && !rules.pattern.test(value)) throw new DecodeError(path, 'unexpected format')
  return value
}

/** null and a missing key both decode to null. */
export function optStr(value: unknown, path: string, rules: StringRules = {}): string | null {
  return value === null || value === undefined ? null : str(value, path, { allowEmpty: true, ...rules })
}

export function bool(value: unknown, path: string): boolean {
  if (typeof value !== 'boolean') throw new DecodeError(path, 'expected a boolean')
  return value
}

export function optBool(value: unknown, path: string): boolean | null {
  return value === null || value === undefined ? null : bool(value, path)
}

/**
 * A number sent as a JSON number or as a decimal string (the matching module serializes
 * decimals as strings, backend/app/matching/engine.py). Never NaN or infinite.
 */
export function numberish(value: unknown, path: string): number {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && /^-?\d{1,15}(?:\.\d{1,6})?$/.test(value)) return Number(value)
  throw new DecodeError(path, 'expected a number')
}

export function optNumberish(value: unknown, path: string): number | null {
  return value === null || value === undefined ? null : numberish(value, path)
}

export function oneOf<T extends string>(value: unknown, allowed: readonly T[], path: string): T {
  if (typeof value !== 'string' || !(allowed as readonly string[]).includes(value)) {
    throw new DecodeError(path, `expected one of ${allowed.join('|')}`)
  }
  return value as T
}

/** Open enumeration: an unknown value maps to `fallback` instead of failing the whole body. */
export function oneOfOr<T extends string>(value: unknown, allowed: readonly T[], fallback: T): T {
  return typeof value === 'string' && (allowed as readonly string[]).includes(value) ? (value as T) : fallback
}

export function arr<T>(value: unknown, path: string, item: (v: unknown, p: string) => T, max = 1_000): T[] {
  if (!Array.isArray(value)) throw new DecodeError(path, 'expected an array')
  if (value.length > max) throw new DecodeError(path, 'array too long')
  return value.map((v, i) => item(v, `${path}[${i}]`))
}

/** Missing or null array decodes to []. */
export function optArr<T>(value: unknown, path: string, item: (v: unknown, p: string) => T, max = 1_000): T[] {
  return value === null || value === undefined ? [] : arr(value, path, item, max)
}

const ISO_TIMESTAMP = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?(?:Z|[+-]\d{2}:\d{2})$/

export function timestamp(value: unknown, path: string): string {
  const s = str(value, path, { max: 40, pattern: ISO_TIMESTAMP })
  if (Number.isNaN(Date.parse(s))) throw new DecodeError(path, 'invalid timestamp')
  return s
}

export function optTimestamp(value: unknown, path: string): string | null {
  return value === null || value === undefined ? null : timestamp(value, path)
}

// Ids are UUID strings (API_SPEC 1.1); accept any URL-safe id so a non-UUID test id still works,
// but never anything that could change a path when interpolated (apiPath also encodes).
const ID = /^[A-Za-z0-9_-]{1,64}$/

export function id(value: unknown, path: string): string {
  return str(value, path, { max: 64, pattern: ID })
}

export function isSafeId(value: string): boolean {
  return ID.test(value)
}

/** For 202 bodies whose content the UI must not depend on (uniform "check your email"). */
export function anyObject(value: unknown): Json {
  return record(value, 'body')
}
