// Bundle-size budget check (P1-T03A, NFR-PERF-3). Node stdlib only.
// Measures the gzip size of the INITIAL JS referenced by dist/index.html
// (module scripts and modulepreload links) against a budget.
// Budget: BUNDLE_BUDGET_KB env var, default 200 kB gzip; re-baseline by measurement.
import { readFileSync, existsSync } from 'node:fs'
import { gzipSync } from 'node:zlib'
import { join, resolve } from 'node:path'

const dist = resolve(process.argv[2] ?? 'dist')
const budgetKb = Number(process.env.BUNDLE_BUDGET_KB ?? 200)
if (!Number.isFinite(budgetKb) || budgetKb <= 0) {
  console.error(`FAIL: invalid BUNDLE_BUDGET_KB=${process.env.BUNDLE_BUDGET_KB}`)
  process.exit(1)
}

const indexPath = join(dist, 'index.html')
if (!existsSync(indexPath)) {
  console.error(`NOT RUN: ${indexPath} missing; run "npm run build" first`)
  process.exit(1)
}

const html = readFileSync(indexPath, 'utf8')
const refs = new Set()
for (const tag of html.match(/<(?:script|link)\b[^>]*>/gi) ?? []) {
  const isScript = /^<script\b/i.test(tag) && /\btype=["']module["']/i.test(tag)
  const isPreload = /^<link\b/i.test(tag) && /\brel=["']modulepreload["']/i.test(tag)
  if (!isScript && !isPreload) continue
  const m = tag.match(/\b(?:src|href)=["']([^"']+)["']/i)
  if (m && /\.m?js(\?|$)/.test(m[1])) refs.add(m[1].split('?')[0])
}

if (refs.size === 0) {
  console.error('FAIL: no initial JS found in dist/index.html')
  process.exit(1)
}

let total = 0
for (const ref of refs) {
  const file = join(dist, ref.replace(/^\//, ''))
  if (!existsSync(file)) {
    console.error(`FAIL: referenced file missing: ${file}`)
    process.exit(1)
  }
  const gz = gzipSync(readFileSync(file)).length
  total += gz
  console.log(`${ref}: ${(gz / 1000).toFixed(2)} kB gzip`)
}

const totalKb = total / 1000
const verdict = totalKb <= budgetKb ? 'PASS' : 'FAIL'
console.log(`${verdict}: initial JS ${totalKb.toFixed(2)} kB gzip, budget ${budgetKb} kB`)
process.exit(totalKb <= budgetKb ? 0 : 1)
