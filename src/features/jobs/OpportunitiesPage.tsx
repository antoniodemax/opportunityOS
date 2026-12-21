import { useMemo } from 'react'
import { navigate, useSearch } from '../../app/navigation.ts'
import { DataView } from '../../components/state/DataView.tsx'
import { EmptyState } from '../../components/state/EmptyState.tsx'
import { Button } from '../../components/ui/Button.tsx'
import { FormError } from '../../components/ui/Field.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'
import type { PartialFailureItem, Staleness } from '../../lib/viewState.ts'
import { RequireVerified } from '../auth/RequireVerified.tsx'
import { useFeatures } from '../system/featuresContext.ts'
import { FilterPanel } from './FilterPanel.tsx'
import { filtersToApiQuery, hasNarrowingFilters, parseFilters, type JobFilters } from './filters.ts'
import { JobCard } from './JobCard.tsx'
import { FIT_DISCLAIMER } from './matchDisplay.ts'
import { useJobList, type JobList } from './useJobList.ts'

export function OpportunitiesPage() {
  return (
    <>
      <PageHeader index="02" kicker="Discovery" title="Jobs">
        Listings from licensed job sources, each with its source, age, fit and eligibility shown separately.
      </PageHeader>
      <RequireVerified>
        <JobsView />
      </RequireVerified>
    </>
  )
}

function JobsView() {
  const search = useSearch()
  const filters = useMemo(() => parseFilters(search), [search])
  const features = useFeatures()
  const sources = features.state.status === 'success' ? features.state.data.sources : null
  // Keyed by the query: a filter change remounts the list with a fresh loading state, and the
  // filter form re-reads the URL after Back/Forward.
  const key = filtersToApiQuery(filters, null)

  return (
    <div className="grid gap-6 lg:grid-cols-[17rem_minmax(0,1fr)] lg:items-start">
      <aside>
        <FilterPanel key={key} filters={filters} sources={sources} />
      </aside>
      <div className="min-w-0 space-y-4">
        <p className="text-xs text-ink-muted">{FIT_DISCLAIMER}</p>
        <JobResults key={key} filters={filters} />
      </div>
    </div>
  )
}

function staleness(list: JobList): Staleness | null {
  const stale = list.items.filter((i) => i.source.stale)
  if (stale.length === 0) return null
  const times = stale.map((i) => i.source.lastSuccessAt).filter((t): t is string => t !== null)
  // Oldest known success: the honest lower bound on how out of date the list may be.
  const oldest = times.sort()[0] ?? null
  return { lastSuccessAt: oldest }
}

function partialFailures(list: JobList): PartialFailureItem[] {
  const out: PartialFailureItem[] = []
  const noFit = list.items.filter((i) => i.fitUnavailable).length
  if (noFit > 0) out.push({ key: 'fit', label: `Fit for ${noFit} job${noFit === 1 ? '' : 's'}`, reason: 'matching was unavailable' })
  else if (list.partial) out.push({ key: 'partial', label: 'Some match results', reason: 'the server reported a partial result' })
  if (list.rejectedCount > 0) {
    out.push({
      key: 'rejected',
      label: `${list.rejectedCount} listing${list.rejectedCount === 1 ? '' : 's'}`,
      reason: 'the server sent data this app does not understand, so they are not shown',
    })
  }
  return out
}

function EmptyJobs({ filters }: { readonly filters: JobFilters }) {
  if (filters.state === 'saved') return <EmptyState title="You have not saved any jobs yet." />
  if (filters.state === 'dismissed') return <EmptyState title="You have not dismissed any jobs." />
  if (hasNarrowingFilters(filters)) {
    return (
      <EmptyState
        title="No jobs match these filters."
        action={
          <Button variant="quiet" onClick={() => navigate('/opportunities')}>
            Clear all filters
          </Button>
        }
      >
        Try fewer filters or a wider date range.
      </EmptyState>
    )
  }
  return (
    <EmptyState title="No jobs have been ingested yet.">
      Listings appear after a licensed job source is enabled and has completed a run. No sample jobs are shown in the
      meantime.
    </EmptyState>
  )
}

function JobResults({ filters }: { readonly filters: JobFilters }) {
  const list = useJobList(filters)

  return (
    <DataView
      resource={list.state}
      rules={{
        isEmpty: (l) => l.items.length === 0 && l.rejectedCount === 0,
        staleness,
        partialFailures,
      }}
      subject="job listings"
      onRetry={list.retry}
      empty={<EmptyJobs filters={filters} />}
    >
      {(l) => (
        <div className="space-y-4">
          <p className="text-sm text-ink-muted" aria-live="polite">
            Showing {l.items.length}
            {l.approxTotal !== null && l.approxTotal >= l.items.length ? ` of about ${l.approxTotal}` : ''} job
            {l.items.length === 1 ? '' : 's'}.
            {filters.sort === 'fit_desc' && (
              <> {l.sortNote ?? 'Fit sorting ranks at most the first 500 jobs that match the filters.'}</>
            )}
          </p>
          <ol className="space-y-3">
            {l.items.map((job) => (
              <li key={job.id}>
                <JobCard job={job} onStateChange={(s) => list.setItemState(job.id, s)} />
              </li>
            ))}
          </ol>
          {list.moreError !== null && <FormError error={list.moreError} />}
          {l.nextCursor !== null ? (
            <Button variant="quiet" onClick={list.loadMore} disabled={list.moreStatus === 'loading'}>
              {list.moreStatus === 'loading' ? 'Loading more…' : list.moreError !== null ? 'Try loading more again' : 'Load more'}
            </Button>
          ) : (
            l.items.length > 0 && <p className="label">End of results</p>
          )}
        </div>
      )}
    </DataView>
  )
}
