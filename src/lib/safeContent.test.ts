/// <reference types="node" />
// FR-SRC-7 / SEC-XSS-04 client-side guarantees for the safe renderer (pure logic). The DOM
// rendering assertion ("script-like text appears as text") is a component test: BLOCKED until
// D-002; React's text-child escaping is relied on and the Playwright XSS corpus is P1-T26.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { normalizeSafeTree, SAFE_LIMITS, safeHref, UNTRUSTED_LINK_REL } from './safeContent.ts'

test('safeHref allows only absolute http(s) URLs without credentials', () => {
  assert.equal(safeHref('https://example.org/jobs/1'), 'https://example.org/jobs/1')
  assert.equal(safeHref('http://example.org'), 'http://example.org/')
  const rejected = [
    'javascript:alert(1)',
    'JaVaScRiPt:alert(1)',
    ' javascript:alert(1)',
    'java\tscript:alert(1)',
    'java\nscript:alert(1)',
    'data:text/html,<script>alert(1)</script>',
    'vbscript:msgbox(1)',
    'file:///etc/passwd',
    '//evil.example/x',
    '/relative/path',
    'https://user:pass@example.org/',
    'https://exa mple.org/',
    'https://example.org/\u202e',
    'https:',
    '',
    `https://example.org/${'a'.repeat(SAFE_LIMITS.maxHrefLength)}`,
  ]
  for (const href of rejected) assert.equal(safeHref(href), null, JSON.stringify(href))
})

test('markup inside text stays a text node', () => {
  const tree = normalizeSafeTree([{ type: 'paragraph', children: [{ type: 'text', text: '<script>alert(1)</script>' }] }])
  assert.deepEqual(tree, [{ type: 'paragraph', children: [{ type: 'text', text: '<script>alert(1)</script>' }] }])
})

test('unknown node types (script, image, iframe, raw html) are dropped; their text survives only as text', () => {
  const tree = normalizeSafeTree({
    blocks: [
      { type: 'script', text: 'alert(1)' },
      { type: 'html', html: '<img src=x onerror=alert(1)>' },
      {
        type: 'paragraph',
        children: [
          { type: 'image', src: 'https://tracker.example/p.gif' },
          { type: 'iframe', src: 'https://evil.example' },
          { type: 'span', text: 'kept words' },
          { type: 'text', text: 'ok', onclick: 'alert(1)' },
        ],
      },
    ],
  })
  assert.deepEqual(tree, [
    { type: 'paragraph', children: [{ type: 'text', text: 'kept words' }, { type: 'text', text: 'ok' }] },
  ])
})

test('links with bad schemes keep their words but lose the link', () => {
  const tree = normalizeSafeTree([
    {
      type: 'paragraph',
      children: [
        { type: 'link', href: 'javascript:alert(1)', children: [{ type: 'text', text: 'click' }] },
        { type: 'link', href: 'https://example.org/', children: [{ type: 'text', text: 'good' }] },
      ],
    },
  ])
  assert.deepEqual(tree, [
    {
      type: 'paragraph',
      children: [
        { type: 'text', text: 'click' },
        { type: 'link', href: 'https://example.org/', children: [{ type: 'text', text: 'good' }] },
      ],
    },
  ])
  assert.equal(UNTRUSTED_LINK_REL, 'nofollow noopener noreferrer')
})

test('headings are clamped below the page headings', () => {
  const tree = normalizeSafeTree([
    { type: 'heading', level: 1, children: [{ type: 'text', text: 'Big' }] },
    { type: 'heading', level: 4, children: [{ type: 'text', text: 'Small' }] },
  ])
  assert.deepEqual(tree.map((b) => b.type === 'heading' && b.level), [3, 4])
})

test('bidi override characters are removed from text', () => {
  const tree = normalizeSafeTree([{ type: 'paragraph', children: [{ type: 'text', text: 'abc\u202edef\u2066' }] }])
  assert.deepEqual(tree, [{ type: 'paragraph', children: [{ type: 'text', text: 'abcdef' }] }])
})

test('deep nesting and huge trees are bounded', () => {
  let node: Record<string, unknown> = { type: 'text', text: 'deep' }
  for (let i = 0; i < 100; i += 1) node = { type: 'strong', children: [node] }
  const deep = normalizeSafeTree([{ type: 'paragraph', children: [node] }])
  assert.deepEqual(deep, [], 'text below the depth cap is not rendered')

  const many = Array.from({ length: SAFE_LIMITS.maxNodes * 2 }, () => ({
    type: 'paragraph',
    children: [{ type: 'text', text: 'x' }],
  }))
  const out = normalizeSafeTree(many)
  assert.ok(out.length <= SAFE_LIMITS.maxNodes / 2 + 1, `got ${out.length} blocks`)
})

test('garbage input yields an empty tree, never a throw', () => {
  for (const input of [null, undefined, 'string', 42, { blocks: 'x' }, [null, 1, 'a']]) {
    assert.deepEqual(normalizeSafeTree(input), [])
  }
})
