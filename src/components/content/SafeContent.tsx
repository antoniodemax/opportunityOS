import { useMemo } from 'react'
import {
  cleanPlainText,
  normalizeSafeTree,
  UNTRUSTED_LINK_REL,
  UNTRUSTED_LINK_TARGET,
  type SafeBlock,
  type SafeInline,
} from '../../lib/safeContent.ts'

interface SafeContentProps {
  /** Untrusted node tree from the API (e.g. job `description_sanitized`). Re-validated here. */
  readonly tree: unknown
}

/**
 * The ONLY renderer for server-sanitized rich content (FR-SRC-7.1). React elements only; no
 * raw HTML path exists (the React raw-HTML prop is banned by ESLint and a source guard). Text that looks like
 * markup ("<script>") is rendered as text.
 */
export function SafeContent({ tree }: SafeContentProps) {
  const blocks = useMemo(() => normalizeSafeTree(tree), [tree])
  if (blocks.length === 0) return null
  return <div className="space-y-3 text-[0.9375rem] leading-relaxed text-ink">{blocks.map(renderBlock)}</div>
}

interface SafeTextProps {
  /** Untrusted plain string from the API (job title, company, evidence quote, ...). */
  readonly text: string
  readonly max?: number
}

/**
 * The renderer for untrusted PLAIN text: cleaned by cleanPlainText and emitted as a React text
 * child, so markup-looking input stays visible text. Job strings never reach the DOM any other
 * way (P1-T24 rule: untrusted job content renders only through this module).
 */
export function SafeText({ text, max }: SafeTextProps) {
  return <>{cleanPlainText(text, max)}</>
}

function renderBlock(block: SafeBlock, index: number) {
  switch (block.type) {
    case 'paragraph':
      return <p key={index}>{renderInlines(block.children)}</p>
    case 'heading': {
      const Heading = block.level === 3 ? 'h3' : 'h4'
      return (
        <Heading key={index} className="pt-2 font-display text-base font-semibold">
          {renderInlines(block.children)}
        </Heading>
      )
    }
    case 'list': {
      const List = block.ordered ? 'ol' : 'ul'
      return (
        <List key={index} className={`space-y-1 pl-5 ${block.ordered ? 'list-decimal' : 'list-[square]'}`}>
          {block.items.map((item, i) => (
            <li key={i}>{renderInlines(item.children)}</li>
          ))}
        </List>
      )
    }
  }
}

function renderInlines(nodes: readonly SafeInline[]) {
  return nodes.map((node, index) => {
    switch (node.type) {
      case 'text':
        return node.text
      case 'line_break':
        return <br key={index} />
      case 'strong':
        return <strong key={index}>{renderInlines(node.children)}</strong>
      case 'emphasis':
        return <em key={index}>{renderInlines(node.children)}</em>
      case 'link':
        return (
          <a
            key={index}
            href={node.href}
            rel={UNTRUSTED_LINK_REL}
            target={UNTRUSTED_LINK_TARGET}
            referrerPolicy="no-referrer"
            className="text-signal underline decoration-1 underline-offset-2 hover:decoration-2"
          >
            {renderInlines(node.children)}
            <span className="sr-only"> (opens in a new tab)</span>
          </a>
        )
    }
  })
}
