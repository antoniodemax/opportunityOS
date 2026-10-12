// Mutation helper for forms: one pending flag and one ApiError (with request id) per form.
// Browser-only (React state).
import { useCallback, useRef, useState } from 'react'
import { toApiError, type ApiError } from '../api/errors.ts'

export type SubmitResult<T> = { readonly ok: true; readonly value: T } | { readonly ok: false; readonly error: ApiError }

export interface Submit {
  readonly pending: boolean
  readonly error: ApiError | null
  readonly run: <T>(action: () => Promise<T>) => Promise<SubmitResult<T>>
  readonly clearError: () => void
}

export function useSubmit(): Submit {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)
  const inFlight = useRef(false)

  const run = useCallback(async <T,>(action: () => Promise<T>): Promise<SubmitResult<T>> => {
    if (inFlight.current) return { ok: false, error: toApiError(new Error('busy')) }
    inFlight.current = true
    setPending(true)
    setError(null)
    try {
      return { ok: true, value: await action() }
    } catch (thrown) {
      const apiError = toApiError(thrown)
      setError(apiError)
      return { ok: false, error: apiError }
    } finally {
      inFlight.current = false
      setPending(false)
    }
  }, [])

  const clearError = useCallback(() => setError(null), [])
  return { pending, error, run, clearError }
}
