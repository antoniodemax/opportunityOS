import { Button } from '../ui/Button.tsx'

interface ErrorStateProps {
  /** What failed, in user words ("Server status could not be loaded"). */
  readonly title: string
  /** Safe message from the error envelope (API_SPEC 1.5); rendered as text only. */
  readonly message: string
  /** Request id from the envelope or X-Request-Id; shown so support can trace it. */
  readonly requestId: string | null
  readonly onRetry?: () => void
}

/** Error with retry and request id (FR-UX-2, P1-T13 acceptance 3). */
export function ErrorState({ title, message, requestId, onRetry }: ErrorStateProps) {
  return (
    <div role="alert" className="rounded-panel border border-danger/50 bg-danger-wash p-5">
      <p className="label mb-2 text-danger">Error</p>
      <p className="font-display text-lg font-semibold text-ink">{title}</p>
      <p className="mt-1 max-w-prose text-sm text-ink-muted">{message}</p>
      <div className="mt-4 flex flex-wrap items-center gap-x-6 gap-y-3">
        {onRetry !== undefined && (
          <Button variant="quiet" onClick={onRetry}>
            Try again
          </Button>
        )}
        <p className="font-mono text-xs text-ink-muted">
          <span className="label mr-2">Request ID</span>
          {requestId === null ? (
            <span>not available</span>
          ) : (
            <code className="select-all break-all text-ink">{requestId}</code>
          )}
        </p>
      </div>
    </div>
  )
}
