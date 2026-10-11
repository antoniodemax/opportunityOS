import type { ReactNode } from 'react'

interface NotYetAvailableProps {
  readonly title: string
  readonly children: ReactNode
}

/**
 * An area that exists in the navigation but is not built yet. States that plainly and shows
 * no sample content (FR-UX-2.2: no fabricated placeholders presented as real).
 */
export function NotYetAvailable({ title, children }: NotYetAvailableProps) {
  return (
    <div className="rounded-panel border border-dashed border-line-strong bg-surface-sunk px-5 py-8 sm:px-8">
      <p className="label mb-3">
        <span aria-hidden="true" className="mr-2 inline-block size-1.5 rounded-full bg-ink-faint align-middle" />
        Not yet available
      </p>
      <p className="max-w-prose font-display text-lg font-semibold text-ink">{title}</p>
      <div className="mt-2 max-w-prose space-y-2 text-sm leading-relaxed text-ink-muted">{children}</div>
    </div>
  )
}
