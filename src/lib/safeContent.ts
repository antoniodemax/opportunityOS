// Sanitized-content model (FR-SRC-7, SECURITY.md section 7).
//
// The server sanitizes untrusted job descriptions into a restricted node tree (allowlist:
// paragraph, heading, list, list item, strong, emphasis, link, line break, text; P1-T17).
// The client does NOT trust that it did: `normalizeSafeTree` re-validates every node, drops
// anything unknown, caps depth and size, and re-checks link schemes at render time (a stored
// bad URL must still not execute, SEC-XSS-04). Rendering is done by <SafeContent> with React
// elements only; text is always a React text child, so markup inside strings stays text.
//
// PROVISIONAL CONTRACT: the exact JSON shape is fixed by P1-T17/T20 (server sanitizer and
// EP-JOB-02). Field names here must be reconciled with that schema when it lands.

export type SafeInline =
  | { readonly type: 'text'; readonly text: string }
  | { readonly type: 'strong' | 'emphasis'; readonly children: readonly SafeInline[] }
  | { readonly type: 'link'; readonly href: string; readonly children: readonly SafeInline[] }
  | { readonly type: 'line_break' }

export type SafeBlock =
  | { readonly type: 'paragraph'; readonly children: readonly SafeInline[] }
  | { readonly type: 'heading'; readonly level: 3 | 4; readonly children: readonly SafeInline[] }
  | { readonly type: 'list'; readonly ordered: boolean; readonly items: readonly SafeListItem[] }

export interface SafeListItem {
  readonly children: readonly SafeInline[]
}

export const SAFE_LIMITS = {
  maxDepth: 8,
  maxNodes: 5_000,
  /** Per text node. */
  maxTextLength: 20_000,
  /** Across the whole tree: bounds render cost of a hostile description (review L3). */
  maxTotalText: 200_000,
  maxHrefLength: 2_048,
} as const

/** Cut to at most `max` UTF-16 units without splitting a surrogate pair. */
export function cutAtCodePoint(text: string, max: number): string {
  if (text.length <= max) return text
  if (max <= 0) return ''
  let end = max
  const last = text.charCodeAt(end - 1)
  if (last >= 0xd800 && last <= 0xdbff) end -= 1 // high surrogate: its pair would be cut off
  return text.slice(0, end)
}

/**
 * Link scheme allowlist applied at render time. Only absolute https/http URLs without
 * credentials. Everything else (javascript:, data:, vbscript:, file:, relative and
 * protocol-relative URLs, control characters) returns null and the link renders as text.
 */
export function safeHref(raw: string): string | null {
  if (raw.length === 0 || raw.length > SAFE_LIMITS.maxHrefLength) return null
  // Reject control characters and whitespace anywhere: browsers strip some of them, which is
  // how `java\tscript:` style payloads slip past naive checks.
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u0020\u007f-\u009f]/.test(raw)) return null
  // Bidi controls and zero-width characters can disguise where a link points.
  if (/[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]/.test(raw)) return null
  if (!/^https?:\/\//i.test(raw)) return null
  let url: URL
  try {
    url = new URL(raw)
  } catch {
    return null
  }
  if (url.protocol !== 'https:' && url.protocol !== 'http:') return null
  if (url.username !== '' || url.password !== '') return null
  if (url.hostname === '') return null
  return url.href
}

/** rel/target applied to every link from untrusted content (FR-SRC-7.4, SEC-XSS-04). */
export const UNTRUSTED_LINK_REL = 'nofollow noopener noreferrer'
export const UNTRUSTED_LINK_TARGET = '_blank'

interface Budget {
  nodes: number
  text: number
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function cleanText(value: unknown, budget: Budget): string | null {
  if (typeof value !== 'string') return null
  // Drop bidi override/isolate controls (RK-9 mitigation for misleading text).
  const stripped = value.replace(/[\u202a-\u202e\u2066-\u2069]/g, '')
  const remaining = SAFE_LIMITS.maxTotalText - budget.text
  const text = cutAtCodePoint(stripped, Math.min(SAFE_LIMITS.maxTextLength, remaining))
  budget.text += text.length
  return text
}

function take(budget: Budget): boolean {
  budget.nodes += 1
  return budget.nodes <= SAFE_LIMITS.maxNodes
}

// `inLink`: true while normalizing a link's children. A nested link is flattened to its
// content (review L2): <a> inside <a> is invalid HTML and lets one link disguise another.
function normalizeInlines(value: unknown, depth: number, budget: Budget, inLink = false): SafeInline[] {
  if (!Array.isArray(value) || depth > SAFE_LIMITS.maxDepth) return []
  const out: SafeInline[] = []
  for (const node of value) {
    const inline = normalizeInline(node, depth, budget, inLink)
    if (inline !== null) out.push(...inline)
  }
  return out
}

function normalizeInline(node: unknown, depth: number, budget: Budget, inLink: boolean): SafeInline[] | null {
  if (!isRecord(node) || !take(budget)) return null
  switch (node.type) {
    case 'text': {
      const text = cleanText(node.text, budget)
      return text === null || text === '' ? null : [{ type: 'text', text }]
    }
    case 'line_break':
      return [{ type: 'line_break' }]
    case 'strong':
    case 'emphasis': {
      const children = normalizeInlines(node.children, depth + 1, budget, inLink)
      return children.length === 0 ? null : [{ type: node.type, children }]
    }
    case 'link': {
      const children = normalizeInlines(node.children, depth + 1, budget, true)
      if (inLink) return children.length === 0 ? null : children
      const href = typeof node.href === 'string' ? safeHref(node.href) : null
      // A link with a rejected URL keeps its words but loses the link (no silent drop of text).
      if (href === null) return children.length === 0 ? null : children
      if (children.length > 0) return [{ type: 'link', href, children }]
      // No link text: show only the host, charged to the text budget (re-review L3).
      const fallback = cleanText(new URL(href).host, budget)
      return fallback === null || fallback === '' ? null : [{ type: 'link', href, children: [{ type: 'text', text: fallback }] }]
    }
    default:
      // Unknown inline node: keep any text it carries, never its type.
      return typeof node.text === 'string'
        ? normalizeInline({ type: 'text', text: node.text }, depth, budget, inLink)
        : null
  }
}

function normalizeBlock(node: unknown, budget: Budget): SafeBlock | null {
  if (!isRecord(node) || !take(budget)) return null
  switch (node.type) {
    case 'paragraph': {
      const children = normalizeInlines(node.children, 1, budget)
      return children.length === 0 ? null : { type: 'paragraph', children }
    }
    case 'heading': {
      const children = normalizeInlines(node.children, 1, budget)
      if (children.length === 0) return null
      // Headings inside a description never compete with the page's own h1/h2.
      return { type: 'heading', level: node.level === 4 ? 4 : 3, children }
    }
    case 'list': {
      if (!Array.isArray(node.items)) return null
      const items: SafeListItem[] = []
      for (const item of node.items) {
        if (!isRecord(item) || !take(budget)) continue
        const children = normalizeInlines(item.children, 2, budget)
        if (children.length > 0) items.push({ children })
      }
      return items.length === 0 ? null : { type: 'list', ordered: node.ordered === true, items }
    }
    default:
      return null
  }
}

/**
 * Plain untrusted text (job title, company, location, evidence quote) for <SafeText>:
 * control characters become spaces, bidi overrides and zero-width characters are removed
 * (they can disguise what a string says), whitespace is collapsed and the length is capped.
 * The result is rendered as a React text child, never as markup.
 */
export function cleanPlainText(value: string, max = 1_000): string {
  const cleaned = value
    // eslint-disable-next-line no-control-regex
    .replace(/[\u0000-\u001f\u007f-\u009f]/g, ' ')
    .replace(/[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
  const cut = cutAtCodePoint(cleaned, max)
  return cut.length < cleaned.length ? `${cut}…` : cut
}

/** Validate an untrusted node tree into the allowlisted shape. Never throws. */
export function normalizeSafeTree(value: unknown): SafeBlock[] {
  const blocks = isRecord(value) && Array.isArray(value.blocks) ? value.blocks : value
  if (!Array.isArray(blocks)) return []
  const budget: Budget = { nodes: 0, text: 0 }
  const out: SafeBlock[] = []
  for (const node of blocks) {
    const block = normalizeBlock(node, budget)
    if (block !== null) out.push(block)
    if (budget.nodes > SAFE_LIMITS.maxNodes) break
  }
  return out
}
