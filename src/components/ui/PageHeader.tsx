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
export function PageHeader({ title, children }: PageHeaderProps) {
  return (
    <header className="mb-6 sm:mb-8">
      <h1
        id="page-title"
        tabIndex={-1}
        className="text-[1.75rem] leading-tight font-bold tracking-[-0.02em] text-balance text-ink outline-none sm:text-[2rem]"
      >
        {title}
      </h1>
      {children !== undefined && (
        <div className="mt-2 max-w-2xl text-[0.9375rem] leading-relaxed text-pretty text-ink-muted">{children}</div>
      )}
    </header>
  )
}
