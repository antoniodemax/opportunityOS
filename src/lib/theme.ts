// Colour theme preference. Light is the default; the user can pick System (follow the OS)
// or Dark. Held in memory only: web storage and cookies are banned in this app
// (FR-AUTH-3.1), so a full reload returns to the default. Applied as data-theme on <html>;
// src/index.css keys the dark tokens off it.

export const THEMES = ['light', 'system', 'dark'] as const
export type Theme = (typeof THEMES)[number]
export const DEFAULT_THEME: Theme = 'light'

/** Any unknown value falls back to the default. */
export function parseTheme(value: unknown): Theme {
  return typeof value === 'string' && (THEMES as readonly string[]).includes(value) ? (value as Theme) : DEFAULT_THEME
}

export function applyTheme(theme: Theme, root: { setAttribute(name: string, value: string): void }): void {
  root.setAttribute('data-theme', theme)
}
