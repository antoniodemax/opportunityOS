import assert from 'node:assert/strict'
import { test } from 'node:test'
import { applyTheme, DEFAULT_THEME, parseTheme } from './theme.ts'

test('light is the default theme', () => {
  assert.equal(DEFAULT_THEME, 'light')
  assert.equal(parseTheme(undefined), 'light')
})

test('only known themes are accepted', () => {
  assert.equal(parseTheme('dark'), 'dark')
  assert.equal(parseTheme('system'), 'system')
  assert.equal(parseTheme('Dark'), 'light')
  assert.equal(parseTheme('<script>'), 'light')
  assert.equal(parseTheme(42), 'light')
})

test('apply sets data-theme on the root', () => {
  const attrs: Record<string, string> = {}
  applyTheme('system', { setAttribute: (n, v) => void (attrs[n] = v) })
  assert.equal(attrs['data-theme'], 'system')
})
