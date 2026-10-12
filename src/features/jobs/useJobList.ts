// Keyset-paged job list (EP-JOB-01). The owning component is keyed by the filter query, so a
// filter change remounts it with a fresh "loading" state. Browser-only.
import { useCallback, useEffect, useRef, useState } from 'react'
import { apiClient } from '../../api/client.ts'
import { CLIENT_ERROR_CODES, toApiError, type ApiError } from '../../api/errors.ts'
import { listJobs, type JobListItem, type JobState } from '../../api/jobs.ts'
import type { ResourceState } from '../../lib/viewState.ts'
import { filtersToApiQuery, type JobFilters } from './filters.ts'

export interface JobList {
  readonly items: readonly JobListItem[]
  readonly rejectedCount: number
  readonly partial: boolean
  readonly sortNote: string | null
  readonly approxTotal: number | null
  readonly nextCursor: string | null
}

export interface JobListResource {
  readonly state: ResourceState<JobList>
  readonly retry: () => void
  readonly loadMore: () => void
  readonly moreStatus: 'idle' | 'loading'
  readonly moreError: ApiError | null
  readonly setItemState: (jobId: string, state: JobState) => void
}

export function useJobList(filters: JobFilters): JobListResource {
  const [state, setState] = useState<ResourceState<JobList>>({ status: 'loading' })
  const [attempt, setAttempt] = useState(0)
  const [moreStatus, setMoreStatus] = useState<'idle' | 'loading'>('idle')
  const [moreError, setMoreError] = useState<ApiError | null>(null)
  const more = useRef<AbortController | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    listJobs(apiClient, filtersToApiQuery(filters, null), controller.signal).then(
      (page) => {
        if (controller.signal.aborted) return
        setState({
          status: 'success',
          receivedAt: Date.now(),
          data: {
            items: page.items,
            rejectedCount: page.rejectedCount,
            partial: page.partial,
            sortNote: page.sortNote,
            approxTotal: page.approxTotal,
            nextCursor: page.nextCursor,
          },
        })
      },
      (thrown: unknown) => {
        const error = toApiError(thrown)
        if (controller.signal.aborted || error.code === CLIENT_ERROR_CODES.aborted) return
        setState({ status: 'error', error })
      },
    )
    return () => {
      controller.abort()
      more.current?.abort()
    }
  }, [filters, attempt])

  const retry = useCallback(() => {
    setState({ status: 'loading' })
    setMoreError(null)
    setAttempt((n) => n + 1)
  }, [])

  const loadMore = useCallback(() => {
    if (state.status !== 'success' || state.data.nextCursor === null || more.current !== null) return
    const controller = new AbortController()
    more.current = controller
    setMoreStatus('loading')
    setMoreError(null)
    listJobs(apiClient, filtersToApiQuery(filters, state.data.nextCursor), controller.signal)
      .then(
        (page) => {
          if (controller.signal.aborted) return
          setState((prev) => {
            if (prev.status !== 'success') return prev
            const seen = new Set(prev.data.items.map((i) => i.id))
            return {
              status: 'success',
              receivedAt: Date.now(),
              data: {
                items: [...prev.data.items, ...page.items.filter((i) => !seen.has(i.id))],
                rejectedCount: prev.data.rejectedCount + page.rejectedCount,
                partial: prev.data.partial || page.partial,
                sortNote: page.sortNote ?? prev.data.sortNote,
                approxTotal: page.approxTotal ?? prev.data.approxTotal,
                nextCursor: page.nextCursor,
              },
            }
          })
        },
        (thrown: unknown) => {
          const error = toApiError(thrown)
          if (!controller.signal.aborted && error.code !== CLIENT_ERROR_CODES.aborted) setMoreError(error)
        },
      )
      .finally(() => {
        if (more.current === controller) more.current = null
        setMoreStatus('idle')
      })
  }, [filters, state])

  const setItemState = useCallback((jobId: string, jobState: JobState) => {
    setState((prev) =>
      prev.status !== 'success'
        ? prev
        : { ...prev, data: { ...prev.data, items: prev.data.items.map((i) => (i.id === jobId ? { ...i, state: jobState } : i)) } },
    )
  }, [])

  return { state, retry, loadMore, moreStatus, moreError, setItemState }
}
