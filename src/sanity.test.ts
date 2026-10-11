/// <reference types="node" />
// Sanity test (P1-T03A). Runs under `node --test` because Vitest is not yet
// owner-approved (DECISIONS.md D-002 PROPOSED). Node cannot import App.tsx
// (CSS/PNG/SVG asset imports, JSX), so this asserts on the module source:
// the app module exists, default-exports App, and main.tsx mounts it.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'

const read = (name: string) =>
  readFileSync(new URL(`./${name}`, import.meta.url), 'utf8')

test('App module default-exports the App component', () => {
  const src = read('App.tsx')
  assert.match(src, /^function App\(\)/m)
  assert.match(src, /^export default App\s*$/m)
})

test('main.tsx imports and renders App', () => {
  const src = read('main.tsx')
  assert.match(src, /import App from '\.\/App\.tsx'/)
  assert.match(src, /<App \/>/)
})
