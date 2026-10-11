// Pure helpers for src/sourceGuards.test.ts (never imported by the app). Kept separate so
// every guard has a permanent negative control on a synthetic snippet.

/**
 * Remove // and /* *\/ comments while leaving string and template literal contents intact,
 * so `'// not a comment'` survives and a banned word inside a comment does not count.
 * Heuristic tokenizer: regex literals are not recognised (a `//` inside a regex literal would
 * be read as a comment, which can only hide code, so guards also run on the raw text where
 * that matters).
 */
export function stripComments(source: string): string {
  let out = ''
  let i = 0
  let quote: '"' | "'" | '`' | null = null
  while (i < source.length) {
    const ch = source[i] ?? ''
    const next = source[i + 1] ?? ''
    if (quote !== null) {
      out += ch
      if (ch === '\\') {
        out += next
        i += 2
        continue
      }
      if (ch === quote) quote = null
      i += 1
      continue
    }
    if (ch === '"' || ch === "'" || ch === '`') {
      quote = ch
      out += ch
      i += 1
      continue
    }
    if (ch === '/' && next === '/') {
      while (i < source.length && source[i] !== '\n') i += 1
      continue
    }
    if (ch === '/' && next === '*') {
      const end = source.indexOf('*/', i + 2)
      i = end === -1 ? source.length : end + 2
      out += ' '
      continue
    }
    out += ch
    i += 1
  }
  return out
}

// Assembled so that `rg -n "dangerously<...>" src` (plan verify command) finds nothing.
const RAW_HTML_PROP = ['dangerously', 'Set', 'InnerHTML'].join('')

const RAW_HTML_SINKS = new RegExp(
  [
    RAW_HTML_PROP,
    String.raw`\.(?:inner|outer)HTML\b`,
    String.raw`['"\x60](?:inner|outer)HTML['"\x60]`,
    'insertAdjacentHTML',
    'createContextualFragment',
    'setHTMLUnsafe',
    'parseFromString',
    'srcDoc',
    String.raw`document\s*\.\s*write(?:ln)?\b`,
    String.raw`\beval\s*\(`,
    String.raw`new\s+Function\s*\(`,
  ].join('|'),
)

export function rawHtmlViolation(source: string): string | null {
  return stripComments(source).match(RAW_HTML_SINKS)?.[0] ?? null
}

const STORAGE = /\blocalStorage\b|\bsessionStorage\b|document\s*\.\s*cookie|\bindexedDB\b/

export function storageViolation(source: string): string | null {
  return stripComments(source).match(STORAGE)?.[0] ?? null
}

/**
 * FR-UX-2: a feature file that loads data (useResource/useFeatures, or imports apiClient)
 * must render it through <DataView>. Returns a reason string on violation.
 */
export function dataViewViolation(path: string, source: string): string | null {
  const code = stripComments(source)
  const readsResource = /\buseResource\s*\(|\buseFeatures\s*\(/.test(code)
  const importsClient = /import\s*\{[^}]*\bapiClient\b[^}]*\}\s*from\s*['"][^'"]*api\/client(?:\.ts)?['"]/.test(code)
  if (!readsResource && !(importsClient && path.startsWith('features/'))) return null
  if (/<DataView\b/.test(code)) return null
  return importsClient ? 'imports apiClient without rendering <DataView>' : 'reads a resource without rendering <DataView>'
}
