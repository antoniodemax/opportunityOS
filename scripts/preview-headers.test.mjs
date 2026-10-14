// Production-build security headers as actually served (P1-T26; NFR-SEC-4, ROADMAP Phase 1 exit
// 10 [L]). Starts `vite preview` on the EXISTING dist/ (run `npm run build` first) on a free
// loopback port, fetches `/`, a deep SPA route and a built JS asset, and asserts every header
// from previewHeaders() (src/security/csp.ts) is served verbatim, the CSP has no unsafe-* /
// wildcard sources, and the built HTML has no inline script/style the CSP would block.
// Node stdlib only (node:test); no browser. The deployed-edge (Vercel/staging) header test is
// BLOCKED on B-02/B-08: no staging exists.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { existsSync, readFileSync } from 'node:fs'
import { createServer } from 'node:net'
import { dirname, join, resolve } from 'node:path'
import { after, before, test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { previewHeaders } from '../src/security/csp.ts'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const dist = join(root, 'dist')
const viteBin = join(root, 'node_modules', 'vite', 'bin', 'vite.js')

function freePort() {
  return new Promise((ok, fail) => {
    const srv = createServer()
    srv.once('error', fail)
    srv.listen(0, '127.0.0.1', () => {
      const { port } = srv.address()
      srv.close(() => ok(port))
    })
  })
}

let child
let base
let output = ''

before(async () => {
  assert.ok(existsSync(join(dist, 'index.html')), 'NOT RUN: dist/index.html missing; run "npm run build" first')
  const port = await freePort()
  base = `http://127.0.0.1:${port}`
  child = spawn(process.execPath, [viteBin, 'preview', '--host', '127.0.0.1', '--port', String(port), '--strictPort'], {
    cwd: root,
    env: { ...process.env, NO_COLOR: '1' },
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  child.stdout.on('data', (d) => (output += d))
  child.stderr.on('data', (d) => (output += d))
  const deadline = Date.now() + 20_000
  for (;;) {
    if (child.exitCode !== null) assert.fail(`vite preview exited (${child.exitCode}): ${output}`)
    try {
      const r = await fetch(`${base}/`)
      await r.arrayBuffer()
      if (r.ok) break
    } catch {
      // not listening yet
    }
    if (Date.now() > deadline) assert.fail(`vite preview did not start within 20 s: ${output}`)
    await new Promise((r) => setTimeout(r, 200))
  }
})

after(() => {
  if (child && child.exitCode === null) child.kill('SIGTERM')
})

const expected = previewHeaders()

function assertSecurityHeaders(res, label) {
  for (const [name, value] of Object.entries(expected)) {
    assert.equal(res.headers.get(name), value, `${label}: ${name}`)
  }
  const csp = res.headers.get('content-security-policy') ?? ''
  assert.doesNotMatch(csp, /unsafe-inline|unsafe-eval|unsafe-hashes|strict-dynamic/, `${label}: unsafe CSP`)
  assert.doesNotMatch(csp, /\*/, `${label}: wildcard source`)
  assert.doesNotMatch(csp, /vercel/i, `${label}: vercel origin`)
  assert.match(csp, /(^|; )script-src 'self'(;|$)/, `${label}: script-src`)
  assert.match(csp, /(^|; )frame-ancestors 'none'(;|$)/, `${label}: frame-ancestors`)
  assert.match(csp, /(^|; )object-src 'none'(;|$)/, `${label}: object-src`)
}

test('index route is served with the production security headers', async () => {
  const res = await fetch(`${base}/`)
  assert.equal(res.status, 200)
  assert.match(res.headers.get('content-type') ?? '', /text\/html/)
  assertSecurityHeaders(res, '/')
  await res.arrayBuffer()
})

test('deep SPA route (history fallback) carries the same headers', async () => {
  const res = await fetch(`${base}/jobs/00000000-0000-4000-8000-000000000000?q=x`)
  assert.equal(res.status, 200)
  assert.match(await res.text(), /<div id="root">/)
  assertSecurityHeaders(res, 'deep route')
})

test('built JS asset carries the headers and nosniff', async () => {
  const html = readFileSync(join(dist, 'index.html'), 'utf8')
  const src = html.match(/<script[^>]+src="([^"]+\.js)"/)?.[1]
  assert.ok(src, 'no module script in dist/index.html')
  const res = await fetch(`${base}${src}`)
  assert.equal(res.status, 200)
  assert.match(res.headers.get('content-type') ?? '', /javascript/)
  assertSecurityHeaders(res, src)
  await res.arrayBuffer()
})

test('built HTML has no inline script, inline style or style attribute (CSP-compatible)', async () => {
  const html = await (await fetch(`${base}/`)).text()
  for (const tag of html.match(/<script\b[^>]*>/gi) ?? []) {
    assert.match(tag, /\bsrc=/, `inline <script> would be blocked by script-src 'self': ${tag}`)
  }
  assert.doesNotMatch(html, /<style\b/i, "inline <style> would be blocked by style-src 'self'")
  assert.doesNotMatch(html, /\sstyle=/i, 'style attribute would be blocked')
  assert.doesNotMatch(html, /\son[a-z]+=/i, 'inline event handler')
})

test('negative control: the assertions reject a response without the headers', () => {
  const bare = new Response('', { headers: { 'content-type': 'text/html' } })
  assert.throws(() => assertSecurityHeaders(bare, 'bare'))
  const unsafe = new Response('', {
    headers: { ...expected, 'Content-Security-Policy': `${expected['Content-Security-Policy']}; script-src 'self' 'unsafe-inline'` },
  })
  assert.throws(() => assertSecurityHeaders(unsafe, 'unsafe'))
})
