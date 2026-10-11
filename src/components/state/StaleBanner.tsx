import { useNow } from '../../lib/useNow.ts'
import { formatAge } from '../../lib/viewState.ts'

interface StaleBannerProps {
  /** What is stale, in user words ("Job listings from Jobicy"). */
  readonly subject: string
  /** Last successful update (ISO 8601) or null if it never succeeded. */
  readonly lastSuccessAt: string | null
  /** Injected clock for deterministic rendering; defaults to a ticking clock. */
  readonly now?: number
}

/** Stale (FR-UX-2, FR-SRC-4.1): data is shown, but its age is stated plainly. */
export function StaleBanner({ subject, lastSuccessAt, now }: StaleBannerProps) {
  const tickingNow = useNow()
  const age = lastSuccessAt === null ? null : formatAge(lastSuccessAt, now ?? tickingNow)
  const detail =
    lastSuccessAt === null
      ? 'It has never updated successfully.'
      : 'The time of the last successful update is unknown.'

  return (
    <div role="status" className="flex gap-3 rounded-panel border border-warn/50 bg-warn-wash px-4 py-3 text-sm">
      <span aria-hidden="true" className="mt-1.5 size-2 shrink-0 rounded-full bg-warn" />
      <p className="text-ink">
        <span className="label mr-2 text-warn">Stale</span>
        <strong className="font-semibold">{subject} may be out of date.</strong>{' '}
        {lastSuccessAt !== null && age !== null ? (
          <>
            Last successful update <time dateTime={lastSuccessAt}>{age} ago</time>.
          </>
        ) : (
          detail
        )}
      </p>
    </div>
  )
}
