/// <reference types="node" />
// Static source guards (P1-T13). These scan the source tree and complement the ESLint rules
// (eslint.config.js) so a disabled lint rule cannot silently reintroduce a banned pattern.
// Component rendering tests are BLOCKED until D-002 (Vitest + Testing Library).
import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'

const SRC = fileURLToPath(new URL('.', import.meta.url))

function walk(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name)
    return entry.isDirectory() ? walk(path) : [path]
  })
}

const sources = walk(SRC)
  .filter((path) => /\.(ts|tsx)$/.test(path) && !/\.test\.ts$/.test(path))
  .map((path) => ({ path: relative(SRC, path), text: readFileSync(path, 'utf8') }))

const read = (name: string) => readFileSync(join(SRC, name), 'utf8')

test('App module default-exports App and main.tsx renders it (replaces the T03A sanity test)', () => {
  assert.match(read('App.tsx'), /^function App\(\)/m)
  assert.match(read('App.tsx'), /^export default App\s*$/m)
  assert.match(read('main.tsx'), /import App from '\.\/App\.tsx'/)
  assert.match(read('main.tsx'), /<App \/>/)
})

test('the Vite demo is gone', () => {
  const names = walk(SRC).map((p) => relative(SRC, p))
  for (const demo of ['App.css', 'assets/hero.png', 'assets/react.svg', 'assets/vite.svg']) {
    assert.ok(!names.includes(demo), demo)
  }
  assert.doesNotMatch(read('App.tsx'), /count is|Get started|vite\.svg/i)
})

// The React raw-HTML prop name is assembled so that the plan's verify command
// (`rg -n "dangerously<...>" src` returns nothing) also holds for this file.
const RAW_HTML_PROP = ['dangerously', 'Set', 'InnerHTML'].join('')
const RAW_HTML_SINKS = new RegExp(`${RAW_HTML_PROP}|\\.innerHTML\\b|\\.outerHTML\\b|insertAdjacentHTML|document\\.write\\b`)

test('no raw HTML sinks anywhere in src (FR-SRC-7, SEC-XSS-06)', () => {
  for (const { path, text } of sources) {
    assert.doesNotMatch(text, RAW_HTML_SINKS, path)
    assert.doesNotMatch(text, /\beval\(|new Function\(/, path)
  }
})

test('no web storage or document.cookie access (FR-AUTH-3.1)', () => {
  for (const { path, text } of sources) {
    // Comments may mention the ban; code may not use it.
    const code = text.replace(/\/\/.*$/gm, '').replace(/\/\*[\s\S]*?\*\//g, '')
    assert.doesNotMatch(code, /\blocalStorage\b|\bsessionStorage\b|document\.cookie|indexedDB/, path)
  }
})

test('no inline style attributes (strict CSP style-src self)', () => {
  for (const { path, text } of sources.filter((s) => s.path.endsWith('.tsx'))) {
    assert.doesNotMatch(text, /\sstyle=\{/, path)
  }
})

test('no <img> elements at all in Phase 1 (no company logos, D10 / SEC-XSS-05)', () => {
  for (const { path, text } of sources.filter((s) => s.path.endsWith('.tsx'))) {
    assert.doesNotMatch(text, /<img\b/, path)
  }
})

test('feature folders exist for every Phase 1 module', () => {
  const features = readdirSync(join(SRC, 'features'))
  for (const name of ['auth', 'profile', 'jobs', 'admin', 'privacy']) assert.ok(features.includes(name), name)
})

// FR-UX-2: a data view renders ResourceState only through <DataView>, which owns the loading,
// empty, stale, error and partial-failure states. Files that read a resource for something
// other than a data view are listed here with the reason; keep this list short.
const NON_VIEW_RESOURCE_READERS: Record<string, string> = {
  'features/system/FeaturesProvider.tsx': 'creates the resource',
  'features/system/featuresContext.ts': 'context definition',
  'features/system/CapabilityBanner.tsx': 'site-wide banner, not a data view; renders its own error line with retry and request id',
  'app/AppShell.tsx': 'connection indicator and nav visibility hint',
  'features/auth/SignInPage.tsx': 'supplementary notice only; page has no data view yet (P1-T14)',
}

test('every data view goes through <DataView> (FR-UX-2)', () => {
  for (const { path, text } of sources) {
    if (!/useResource\(|useFeatures\(/.test(text)) continue
    if (path in NON_VIEW_RESOURCE_READERS || path.startsWith('lib/')) continue
    assert.match(text, /<DataView\b/, `${path} reads a resource but does not render through <DataView>`)
  }
})

test('DataView wires all five shared state components', () => {
  const dataView = read('components/state/DataView.tsx')
  for (const name of ['LoadingState', 'ErrorState', 'StaleBanner', 'PartialFailure']) {
    assert.match(dataView, new RegExp(`<${name}\\b`), name)
  }
  assert.match(dataView, /case 'empty':/)
  assert.match(read('components/state/ErrorState.tsx'), /requestId/)
  assert.match(read('components/state/ErrorState.tsx'), /onRetry/)
})
