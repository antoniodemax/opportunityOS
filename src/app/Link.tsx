import type { AnchorHTMLAttributes, MouseEvent, ReactNode } from 'react'
import { navigate } from './navigation.ts'
import { isInternalPath } from './routes.ts'

interface LinkProps extends Omit<AnchorHTMLAttributes<HTMLAnchorElement>, 'href' | 'style'> {
  /** App-relative path only (no external URLs: those use a plain <a> with the untrusted rel). */
  readonly to: string
  readonly children: ReactNode
}

/** Client-side navigation link. Modified clicks (new tab, etc.) fall through to the browser. */
export function Link({ to, children, onClick, ...rest }: LinkProps) {
  if (!isInternalPath(to)) throw new TypeError('<Link> accepts app-relative paths only')

  function handleClick(event: MouseEvent<HTMLAnchorElement>) {
    onClick?.(event)
    if (
      event.defaultPrevented ||
      event.button !== 0 ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey
    ) {
      return
    }
    event.preventDefault()
    navigate(to)
  }

  return (
    <a href={to} onClick={handleClick} {...rest}>
      {children}
    </a>
  )
}
