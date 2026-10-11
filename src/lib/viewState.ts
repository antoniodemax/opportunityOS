// Honest view states (FR-UX-2). Every data view resolves to exactly one of these before it
// renders, through <DataView> (src/components/state/DataView.tsx). Pure, unit-tested.

import type { ApiError } from '../api/errors.ts'

export interface PartialFailureItem {
  /** Stable key for React lists; never shown. */
  readonly key: string
  /** What could not be loaded, in user words ("Fit score for 3 jobs"). */
  readonly label: string
  readonly reason?: string
}

export interface Staleness {
  /** When the data was last known fresh (ISO 8601). Null when the server never succeeded. */
  readonly lastSuccessAt: string | null
}

export type ResourceState<T> =
  | { readonly status: 'loading' }
  | { readonly status: 'error'; readonly error: ApiError }
  | { readonly status: 'success'; readonly data: T; readonly receivedAt: number }

export type ViewState<T> =
  | { readonly kind: 'loading' }
  | { readonly kind: 'error'; readonly error: ApiError }
  | { readonly kind: 'empty' }
  | {
      readonly kind: 'ready'
      readonly data: T
      readonly stale: Staleness | null
      readonly partial: readonly PartialFailureItem[]
    }

export interface ViewRules<T> {
  isEmpty: (data: T) => boolean
  staleness?: (data: T) => Staleness | null
  partialFailures?: (data: T) => readonly PartialFailureItem[]
}

/**
 * Resolve a resource into the view state to render. Stale and partial are not exclusive with
 * data: the data is still shown, with the banner(s) above it. Empty wins over stale/partial
 * only when there is nothing to show; an empty-but-stale result still reports staleness via
 * the empty state's caller (the view decides the copy).
 */
export function resolveViewState<T>(resource: ResourceState<T>, rules: ViewRules<T>): ViewState<T> {
  switch (resource.status) {
    case 'loading':
      return { kind: 'loading' }
    case 'error':
      return { kind: 'error', error: resource.error }
    case 'success': {
      if (rules.isEmpty(resource.data)) return { kind: 'empty' }
      return {
        kind: 'ready',
        data: resource.data,
        stale: rules.staleness?.(resource.data) ?? null,
        partial: rules.partialFailures?.(resource.data) ?? [],
      }
    }
  }
}

/**
 * Human age of a timestamp relative to `now`, for the stale banner ("3 hours", "2 days").
 * Returns null for an unparseable or future timestamp: the UI then says the age is unknown
 * rather than inventing one.
 */
export function formatAge(isoTimestamp: string, now: number): string | null {
  const then = Date.parse(isoTimestamp)
  if (Number.isNaN(then) || then > now + 60_000) return null
  const seconds = Math.max(0, Math.floor((now - then) / 1000))
  const units: ReadonlyArray<readonly [number, string]> = [
    [86_400, 'day'],
    [3_600, 'hour'],
    [60, 'minute'],
  ]
  for (const [size, name] of units) {
    if (seconds >= size) {
      const n = Math.floor(seconds / size)
      return `${n} ${name}${n === 1 ? '' : 's'}`
    }
  }
  return 'less than a minute'
}
