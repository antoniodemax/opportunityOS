import type { PartialFailureItem } from '../../lib/viewState.ts'

interface PartialFailureProps {
  readonly items: readonly PartialFailureItem[]
}

/** Partial failure (FR-UX-2): most data loaded; these named pieces did not. */
export function PartialFailure({ items }: PartialFailureProps) {
  if (items.length === 0) return null
  return (
    <div role="status" className="rounded-panel border border-info/50 bg-info-wash px-4 py-3 text-sm">
      <p className="text-ink">
        <span className="label mr-2 text-info">Partial</span>
        <strong className="font-semibold">Some information could not be loaded.</strong> Everything else on
        this page is complete.
      </p>
      <ul className="mt-2 list-inside list-[square] space-y-0.5 text-ink-muted marker:text-info">
        {items.map((item) => (
          <li key={item.key}>
            {item.label}
            {item.reason !== undefined && <span className="text-ink-faint"> ({item.reason})</span>}
          </li>
        ))}
      </ul>
    </div>
  )
}
