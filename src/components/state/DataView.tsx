import type { ReactNode } from 'react'
import { resolveViewState, type ResourceState, type ViewRules } from '../../lib/viewState.ts'
import { ErrorState } from './ErrorState.tsx'
import { LoadingState } from './LoadingState.tsx'
import { PartialFailure } from './PartialFailure.tsx'
import { StaleBanner } from './StaleBanner.tsx'

interface DataViewProps<T> {
  readonly resource: ResourceState<T>
  readonly rules: ViewRules<T>
  /** What this view shows, in user words; used by the loading, stale and error states. */
  readonly subject: string
  readonly empty: ReactNode
  readonly onRetry?: () => void
  readonly children: (data: T) => ReactNode
}

/**
 * The one way a data view renders (FR-UX-2, P1-T13 acceptance 3): loading, empty, stale,
 * error-with-retry and partial-failure all come from the shared components.
 * src/sourceGuards.test.ts (via src/testing/sourceChecks.ts) enforces that feature views go
 * through here.
 */
export function DataView<T>({ resource, rules, subject, empty, onRetry, children }: DataViewProps<T>) {
  const view = resolveViewState(resource, rules)
  switch (view.kind) {
    case 'loading':
      return <LoadingState label={subject} />
    case 'error':
      return (
        <ErrorState
          title={`${subject[0]?.toUpperCase() ?? ''}${subject.slice(1)} could not be loaded`}
          message={view.error.message}
          requestId={view.error.requestId}
          {...(onRetry === undefined ? {} : { onRetry })}
        />
      )
    case 'empty':
      return <>{empty}</>
    case 'ready':
      return (
        <div className="space-y-3">
          {view.stale !== null && <StaleBanner subject={subject} lastSuccessAt={view.stale.lastSuccessAt} />}
          <PartialFailure items={view.partial} />
          {children(view.data)}
        </div>
      )
  }
}
