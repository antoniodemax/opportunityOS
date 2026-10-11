/// <reference types="node" />
// Static source guards (P1-T13). These scan the source tree and complement the ESLint rules
// (eslint.config.js) so a disabled lint rule cannot silently reintroduce a banned pattern.
// Component rendering tests are BLOCKED until D-002 (Vitest + Testing Library).
import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'
import { dataViewViolation, rawHtmlViolation, storageViolation, stripComments } from './testing/sourceChecks.ts'

const SRC = fileURLToPath(new URL('.', import.meta.url))

function walk(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name)
    return entry.isDirectory() ? walk(path) : [path]
  })
}

// App sources: everything except tests and the test-only helpers in src/testing/ (which
// necessarily spell out the banned names; a guard below proves the app never imports them).
const sources = walk(SRC)
  .filter((path) => /\.(ts|tsx)$/.test(path) && !/\.test\.ts$/.test(path))
  .map((path) => ({ path: relative(SRC, path), text: readFileSync(path, 'utf8') }))
  .filter(({ path }) => !path.startsWith('testing/'))

test('app code never imports the test-only helpers', () => {
  for (const { path, text } of sources) assert.doesNotMatch(text, /from\s+['"][^'"]*testing\//, path)
})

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

test('no raw HTML sinks anywhere in src (FR-SRC-7, SEC-XSS-06)', () => {
  for (const { path, text } of sources) assert.equal(rawHtmlViolation(text), null, path)
})

test('no web storage or document.cookie access (FR-AUTH-3.1)', () => {
  for (const { path, text } of sources) assert.equal(storageViolation(text), null, path)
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
  'features/system/FeaturesProvider.tsx': 'creates the resource (imports apiClient)',
  'features/system/featuresContext.ts': 'context definition',
  'features/system/CapabilityBanner.tsx': 'site-wide banner, not a data view; renders its own error line with retry and request id',
  'app/AppShell.tsx': 'connection indicator and nav visibility hint',
  'features/auth/SignInPage.tsx': 'supplementary notice only; page has no data view yet (P1-T14)',
}

test('every data view goes through <DataView> (FR-UX-2)', () => {
  for (const { path, text } of sources) {
    if (path in NON_VIEW_RESOURCE_READERS || path.startsWith('lib/')) continue
    assert.equal(dataViewViolation(path, text), null, path)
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

// Negative controls (review L1): every guard must fire on a known-bad snippet, so a broken
// regex cannot turn a guard into a silent pass.
const PROP = ['dangerously', 'Set', 'InnerHTML'].join('')

test('negative control: raw HTML guard fires on each sink, including quoted and computed forms', () => {
  const bad = [
    `<div ${PROP}={{ __html: x }} />`,
    `const p = { '${PROP}': x }`,
    'el.innerHTML = x',
    "el['innerHTML'] = x",
    'el["outerHTML"] = x',
    'el[`innerHTML`] = x',
    "el.insertAdjacentHTML('beforeend', x)",
    'range.createContextualFragment(x)',
    'el.setHTMLUnsafe(x)',
    "new DOMParser().parseFromString(x, 'text/html')",
    '<iframe srcDoc={x} />',
    'document.write(x)',
    'document.writeln(x)',
    'eval(x)',
    'new Function(x)',
  ]
  for (const snippet of bad) assert.notEqual(rawHtmlViolation(snippet), null, snippet)
  assert.equal(rawHtmlViolation('// el.innerHTML is banned\nconst ok = 1'), null, 'comments do not count')
})

test('negative control: storage guard fires on every access form', () => {
  for (const snippet of ["localStorage.setItem('a', 'b')", 'window.sessionStorage', 'globalThis.localStorage', 'self.sessionStorage', 'document.cookie', 'indexedDB.open(x)']) {
    assert.notEqual(storageViolation(snippet), null, snippet)
  }
  assert.equal(storageViolation('/* localStorage is banned */ const a = 1'), null)
})

test('negative control: comment stripper keeps strings and drops comments', () => {
  assert.equal(stripComments("const a = '// not a comment' // real comment"), "const a = '// not a comment' ")
  assert.equal(stripComments('const b = "/* kept */" /* dropped */;'), 'const b = "/* kept */"  ;')
  assert.equal(stripComments("const c = 'it\\'s // kept'"), "const c = 'it\\'s // kept'")
  assert.equal(stripComments('const d = `x ${y} // kept`'), 'const d = `x ${y} // kept`')
  // A banned call hidden after a string that contains comment markers is still seen.
  assert.notEqual(storageViolation("const s = '//'; localStorage.clear()"), null)
})

test('negative control: DataView guard fires for resource readers and apiClient importers', () => {
  assert.notEqual(dataViewViolation('features/jobs/JobsPage.tsx', 'const r = useResource(load)\nreturn <ul />'), null)
  assert.notEqual(
    dataViewViolation('features/jobs/JobsPage.tsx', "import { apiClient } from '../../api/client.ts'\nreturn <ul />"),
    null,
  )
  assert.equal(
    dataViewViolation('features/jobs/JobsPage.tsx', "import { apiClient } from '../../api/client.ts'\nreturn <DataView />"),
    null,
  )
  assert.equal(dataViewViolation('features/jobs/JobsPage.tsx', '// useResource( in a comment\nreturn <ul />'), null)
})
