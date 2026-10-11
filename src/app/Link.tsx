import type { AnchorHTMLAttributes, MouseEvent, ReactNode } from 'react'
import { navigate } from './navigation.ts'
import { toInternalPath } from './routes.ts'

interface LinkProps extends Omit<AnchorHTMLAttributes<HTMLAnchorElement>, 'href' | 'style'> {
  /** App-relative path only (no external URLs: those use a plain <a> with the untrusted rel). */
  readonly to: string
  readonly children: ReactNode
}

/**
 * Client-side navigation link. Modified clicks (new tab, etc.) and links with a non-self
 * `target` (e.g. _blank) fall through to the browser.
 */
export function Link({ to, children, onClick, ...rest }: LinkProps) {
  const normalized = toInternalPath(to)
  if (normalized === null) throw new TypeError('<Link> accepts app-relative paths only')
  const href: string = normalized

  function handleClick(event: MouseEvent<HTMLAnchorElement>) {
    onClick?.(event)
    if (
      event.defaultPrevented ||
      event.button !== 0 ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey ||
      (rest.target !== undefined && rest.target !== '_self')
    ) {
      return
    }
    event.preventDefault()
    navigate(href)
  }

  return (
    <a href={href} onClick={handleClick} {...rest}>
      {children}
    </a>
  )
}
