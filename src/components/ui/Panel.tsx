import type { ReactNode } from 'react'

interface PanelProps {
  readonly label?: string
  readonly heading?: string
  readonly headingLevel?: 2 | 3
  readonly children: ReactNode
  readonly id?: string
}

/** A bordered briefing sheet with corner ticks and an optional instrument label. */
export function Panel({ label, heading, headingLevel = 2, children, id }: PanelProps) {
  const Heading = headingLevel === 2 ? 'h2' : 'h3'
  const headingId = id === undefined ? undefined : `${id}-heading`
  return (
    <section
      id={id}
      aria-labelledby={heading === undefined ? undefined : headingId}
      className="ticked rounded-panel border border-line bg-surface p-5 sm:p-6"
    >
      {label !== undefined && <p className="label mb-2">{label}</p>}
      {heading !== undefined && (
        <Heading id={headingId} className="mb-4 font-display text-xl font-semibold text-ink">
          {heading}
        </Heading>
      )}
      {children}
    </section>
  )
}
