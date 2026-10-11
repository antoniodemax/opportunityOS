// Data-loading hook producing a ResourceState (src/lib/viewState.ts). Aborts in-flight
// requests on unmount and on retry. Browser-only.
import { useCallback, useEffect, useState } from 'react'
import { CLIENT_ERROR_CODES, toApiError } from '../api/errors.ts'
import type { ResourceState } from './viewState.ts'

export interface Resource<T> {
  readonly state: ResourceState<T>
  readonly retry: () => void
}

export function useResource<T>(load: (signal: AbortSignal) => Promise<T>): Resource<T> {
  const [attempt, setAttempt] = useState(0)
  const [state, setState] = useState<ResourceState<T>>({ status: 'loading' })

  useEffect(() => {
    const controller = new AbortController()
    load(controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setState({ status: 'success', data, receivedAt: Date.now() })
      },
      (error: unknown) => {
        const apiError = toApiError(error)
        if (controller.signal.aborted || apiError.code === CLIENT_ERROR_CODES.aborted) return
        setState({ status: 'error', error: apiError })
      },
    )
    return () => controller.abort()
  }, [load, attempt])

  const retry = useCallback(() => {
    setState({ status: 'loading' })
    setAttempt((n) => n + 1)
  }, [])

  return { state, retry }
}
