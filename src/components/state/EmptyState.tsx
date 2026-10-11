import type { ReactNode } from 'react'

interface EmptyStateProps {
  readonly title: string
  readonly children?: ReactNode
  readonly action?: ReactNode
}

/** Empty (FR-UX-2): the request worked and there is genuinely nothing to show. */
export function EmptyState({ title, children, action }: EmptyStateProps) {
  return (
    <div className="rounded-panel border border-dashed border-line-strong bg-surface-sunk px-5 py-8 sm:px-8">
      <p className="label mb-3">Nothing to show</p>
      <p className="max-w-prose font-display text-lg font-semibold text-ink">{title}</p>
      {children !== undefined && <div className="mt-2 max-w-prose text-sm text-ink-muted">{children}</div>}
      {action !== undefined && <div className="mt-5">{action}</div>}
    </div>
  )
}
