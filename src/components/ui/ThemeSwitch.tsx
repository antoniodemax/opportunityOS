import { useId, useSyncExternalStore } from 'react'
import { applyTheme, parseTheme, THEMES, type Theme } from '../../lib/theme.ts'

const LABELS: Readonly<Record<Theme, string>> = { light: 'Light', system: 'System', dark: 'Dark' }

// One in-memory source of truth, shared by every switch on the page (sidebar and footer).
const listeners = new Set<() => void>()
const subscribe = (listener: () => void) => {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}
const current = (): Theme => parseTheme(document.documentElement.getAttribute('data-theme'))

function choose(next: Theme) {
  applyTheme(next, document.documentElement)
  for (const listener of listeners) listener()
}

/** Light / System / Dark. A radio group, so arrow keys move between options. */
export function ThemeSwitch() {
  const theme = useSyncExternalStore(subscribe, current)
  const name = useId()

  return (
    <fieldset className="min-w-0">
      <legend className="sr-only">Colour theme</legend>
      <div className="grid grid-cols-3 gap-1 rounded-lg border border-line p-1">
        {THEMES.map((option) => (
          <label
            key={option}
            className={`flex min-h-8 cursor-pointer items-center justify-center rounded-md px-2 text-xs font-medium transition-colors has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-focus ${
              theme === option ? 'bg-signal-wash text-signal' : 'text-ink-muted hover:text-ink'
            }`}
          >
            <input
              type="radio"
              name={name}
              value={option}
              checked={theme === option}
              onChange={() => choose(option)}
              className="sr-only"
            />
            {LABELS[option]}
          </label>
        ))}
      </div>
    </fieldset>
  )
}
