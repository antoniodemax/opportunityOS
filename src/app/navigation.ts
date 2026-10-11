// Minimal History API store for the router. Browser-only (not imported by node tests).
import { useSyncExternalStore } from 'react'
import { toInternalPath } from './routes.ts'

const listeners = new Set<() => void>()

function emit(): void {
  for (const listener of listeners) listener()
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  window.addEventListener('popstate', listener)
  return () => {
    listeners.delete(listener)
    window.removeEventListener('popstate', listener)
  }
}

const getPathname = (): string => window.location.pathname

export function usePathname(): string {
  return useSyncExternalStore(subscribe, getPathname, () => '/')
}

export function navigate(to: string, { replace = false }: { replace?: boolean } = {}): void {
  const target = toInternalPath(to)
  if (target === null) throw new TypeError('navigate() accepts app-relative paths only')
  if (target === window.location.pathname + window.location.search + window.location.hash) return
  if (replace) window.history.replaceState(null, '', target)
  else window.history.pushState(null, '', target)
  emit()
}
