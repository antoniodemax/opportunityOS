import type { ReactNode } from 'react'

interface PageHeaderProps {
  readonly index: string
  readonly kicker: string
  readonly title: string
  readonly children?: ReactNode
}

/**
 * Page title block. The h1 is the focus target after client-side navigation
 * (id="page-title", tabIndex -1), so screen-reader users hear the new page.
 */
export function PageHeader({ index, kicker, title, children }: PageHeaderProps) {
  return (
    <header className="mb-8 border-b border-line pb-6 sm:mb-10">
      <p className="label mb-3">
        <span className="text-signal">{index}</span>
        <span aria-hidden="true"> / </span>
        <span className="sr-only">, </span>
        {kicker}
      </p>
      <h1
        id="page-title"
        tabIndex={-1}
        className="font-display text-[2rem] leading-[1.1] font-semibold tracking-[-0.01em] text-balance text-ink outline-none sm:text-5xl"
      >
        {title}
      </h1>
      {children !== undefined && (
        <div className="mt-4 max-w-2xl text-base leading-relaxed text-pretty text-ink-muted">{children}</div>
      )}
    </header>
  )
}
