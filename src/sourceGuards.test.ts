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
  // P1-T14/T24: files that only SUBMIT (mutations) or own a resource that a view renders.
  // Each shows pending / error-with-request-id through <FormError> or its own status line.
  'features/auth/SessionProvider.tsx': 'creates the session state; RequireVerified renders its loading/error states',
  'features/auth/SignInPage.tsx': 'login form: mutation only, loads no data',
  'features/auth/ForgotPasswordPage.tsx': 'form: mutation only, loads no data',
  'features/auth/ResetPasswordPage.tsx': 'form: mutation only, loads no data',
  'features/auth/VerifyEmailPage.tsx': 'one POST with its own pending/success/error states',
  'features/auth/ResendVerificationForm.tsx': 'form: mutation only, loads no data',
  'features/auth/ReauthDialog.tsx': 'form: mutation only, loads no data',
  'features/auth/RequireVerified.tsx': 'reads the capability report only to adjust the verification copy (unknown = may not arrive)',
  'features/auth/CheckEmailPage.tsx': 'reads the capability report only to adjust copy; states loading and unknown in the copy',
  'features/jobs/JobStateActions.tsx': 'save/dismiss mutation only',
  'features/jobs/ReportDialog.tsx': 'report mutation only',
  'features/jobs/useJobList.ts': 'resource hook; OpportunitiesPage renders it through <DataView>',
  'features/profile/PreferencesForm.tsx': 'form: mutation only; its data comes from ProfilePage <DataView>',
  // P1-T25
  'features/privacy/ExportPanel.tsx': 'export download: one GET on click with its own pending/success/error (request id) states',
  'features/privacy/DeletionPanel.tsx': 'deletion form: mutation only, loads no data',
  'features/privacy/DeletionStatusPage.tsx': 'one POST with its own pending/result/error states (like VerifyEmailPage)',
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

// ---- P1-T14 / P1-T24 guards -------------------------------------------------------------

test('return-to values are read only through lib/nextPath.ts (toInternalPath, review note)', () => {
  for (const { path, text } of sources) {
    if (path === 'lib/nextPath.ts') continue
    assert.doesNotMatch(stripComments(text), /\.get\(\s*['"]next['"]\s*\)/, path)
  }
})

test('job strings reach the DOM only through <SafeText>/<SafeContent> (FR-SRC-7)', () => {
  const jobViews = sources.filter((s) => s.path.startsWith('features/jobs/') && s.path.endsWith('.tsx'))
  assert.ok(jobViews.length >= 5)
  for (const { path, text } of jobViews) {
    const code = stripComments(text)
    // A bare JSX child {job.title} (not a prop value) would bypass the cleaning.
    assert.doesNotMatch(code, /(?<![=\w])\{\s*job\.(?:title|company|locations|canonicalUrl|applyUrl)(?:\s*\}|\.join\b|\[)/, path)
    for (const use of code.match(/(?:\w+=\{|[\w.]*\()?job\.description\b/g) ?? []) {
      assert.match(use, /^(?:tree=\{|normalizeSafeTree\()job\.description$/, `${path}: ${use}`)
    }
  }
})

test('the hiring-probability phrase appears exactly once in src: the disclaimer (P1-T24 verify)', () => {
  const phrase = new RegExp(['hiring', 'probability'].join(' ') + '|chance of (?:getting|being)', 'gi')
  const all = walk(SRC)
    .filter((p) => /\.(ts|tsx)$/.test(p))
    .map((p) => ({ path: relative(SRC, p), text: readFileSync(p, 'utf8') }))
  const hits = all.flatMap(({ path, text }) => (text.match(phrase) ?? []).map(() => path))
  assert.deepEqual(hits, ['features/jobs/matchDisplay.ts'])
})

test('emailed tokens are sent in a JSON body, never interpolated into an API path', () => {
  const auth = read('api/auth.ts')
  assert.match(auth, /'\/auth\/verify-email', \{ body: \{ token \} \}/)
  assert.match(auth, /'\/auth\/password\/reset', \{ body: \{ token, new_password/)
  assert.doesNotMatch(auth, /apiPath`[^`]*\$\{token\}/)
})

test('negative control: the job-string guard fires on a bare child', () => {
  const re = /(?<![=\w])\{\s*job\.(?:title|company|locations|canonicalUrl|applyUrl)(?:\s*\}|\.join\b|\[)/
  assert.match('<h2>{job.title}</h2>', re)
  assert.match('<p>{job.locations.join(", ")}</p>', re)
  assert.doesNotMatch('<SafeText text={job.title} />', re)
  assert.doesNotMatch('{job.locations.length > 0 && <x />}', re)
})

// ---- P1-T25 guards -------------------------------------------------------------------------

test('the deletion-status token is sent only in a JSON body (EP-PRIV-05, SECURITY F-13)', () => {
  const privacy = read('api/privacy.ts')
  assert.match(privacy, /'\/me\/deletion-status', \{\s*body: \{ token \}/)
  assert.doesNotMatch(privacy, /apiPath`[^`]*\$\{token\}/)
  assert.doesNotMatch(privacy, /deletion-status[^'"`]*[?#]/, 'no query or fragment on the API path')
  assert.doesNotMatch(privacy, /\.get\(\s*['"`]\/me\/deletion-status/, 'never a GET')
})

test('the deletion-status page reads the token only through useFragmentToken and never logs or routes it', () => {
  const page = stripComments(read('features/privacy/DeletionStatusPage.tsx'))
  assert.match(page, /useFragmentToken\(\)/)
  assert.doesNotMatch(page, /location\.hash|location\.href|URLSearchParams/)
  assert.doesNotMatch(page, /console\./)
  assert.doesNotMatch(page, /navigate\([^)]*token|to=\{[^}]*token/)
  // The hook clears the fragment with replaceState (never pushState) before anything else runs.
  const hook = stripComments(read('features/auth/useFragmentToken.ts'))
  assert.match(hook, /consumeFragmentToken\(window\.location, window\.history\)/)
  const lib = stripComments(read('lib/fragmentToken.ts'))
  assert.match(lib, /replaceState\(/)
  assert.doesNotMatch(lib, /pushState\(/)
})

const TOKEN_OR_PII_HANDLERS = new Set(['api/privacy.ts', 'lib/fragmentToken.ts', 'features/auth/useFragmentToken.ts', 'lib/download.ts'])

test('no console output in privacy features or token/download helpers (no tokens or personal data in logs)', () => {
  const checked = sources.filter((s) => s.path.startsWith('features/privacy/') || TOKEN_OR_PII_HANDLERS.has(s.path))
  assert.equal(checked.filter((s) => TOKEN_OR_PII_HANDLERS.has(s.path)).length, TOKEN_OR_PII_HANDLERS.size, 'every listed helper exists')
  for (const { path, text } of checked) {
    assert.doesNotMatch(stripComments(text), /\bconsole\./, path)
  }
})

test('the export download uses an object URL that is revoked, and no web storage', () => {
  const download = stripComments(read('lib/download.ts'))
  assert.match(download, /URL\.createObjectURL\(/)
  assert.match(download, /URL\.revokeObjectURL\(/)
  assert.equal(storageViolation(download), null)
})

// EMAIL_ADAPTER=disabled (API_SPEC EP-META-01): "we sent/emailed" copy lives only in pure copy
// functions that branch on email availability; views never hard-code it.
const SENT_CLAIM = /\bwe (?:sent|emailed|email you)\b/i

test('views never hard-code an "email was sent" claim', () => {
  for (const { path, text } of sources.filter((s) => s.path.endsWith('.tsx'))) {
    assert.doesNotMatch(stripComments(text), SENT_CLAIM, path)
  }
  assert.match('<p>We sent a link</p>', SENT_CLAIM, 'negative control')
})
