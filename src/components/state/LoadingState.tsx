interface LoadingStateProps {
  /** What is loading, in user words ("server status"). */
  readonly label: string
}

/**
 * Loading (FR-UX-2). Deliberately shows NO skeleton rows shaped like data: a placeholder
 * that looks like content is a fabricated placeholder (FR-UX-2.2). One scanning rule only.
 */
export function LoadingState({ label }: LoadingStateProps) {
  return (
    <div role="status" aria-live="polite" className="rounded-panel border border-dashed border-line-strong bg-surface-sunk p-5">
      <p className="label">
        <span className="text-signal">Loading</span> · {label}
      </p>
      <div aria-hidden="true" className="relative mt-4 h-px w-full overflow-hidden bg-line">
        <div className="absolute inset-y-0 left-0 w-2/5 animate-scan bg-signal" />
      </div>
    </div>
  )
}
