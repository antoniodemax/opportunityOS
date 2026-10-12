// Small shared pieces of the job card and detail view: tone chip, attribution line with the
// canonical link (FR-SRC-6, docs/sources/jobicy.md), freshness chips.
import type { ReactNode } from 'react'
import type { JobSource } from '../../api/jobs.ts'
import { SafeText } from '../../components/content/SafeContent.tsx'
import { UNTRUSTED_LINK_REL, UNTRUSTED_LINK_TARGET } from '../../lib/safeContent.ts'
import { useNow } from '../../lib/useNow.ts'
import { freshnessChips, safeExternalUrl, type Chip, type Tone } from './matchDisplay.ts'

const TONES: Record<Tone, string> = {
  ok: 'border-ok/50 bg-ok-wash text-ink',
  danger: 'border-danger/50 bg-danger-wash text-ink',
  warn: 'border-warn/50 bg-warn-wash text-ink',
  info: 'border-info/50 bg-info-wash text-ink',
  neutral: 'border-line-strong bg-surface-sunk text-ink-muted',
}

export function ToneChip({ tone, children }: { readonly tone: Tone; readonly children: ReactNode }) {
  return (
    <span className={`inline-flex items-center rounded-[3px] border px-2 py-0.5 font-mono text-[0.6875rem] tracking-wide ${TONES[tone]}`}>
      {children}
    </span>
  )
}

export function ChipList({ chips }: { readonly chips: readonly Chip[] }) {
  return (
    <ul className="flex flex-wrap gap-1.5" aria-label="Freshness">
      {chips.map((chip) => (
        <li key={chip.key}>
          <ToneChip tone={chip.tone}>{chip.label}</ToneChip>
        </li>
      ))}
    </ul>
  )
}

interface FreshnessProps {
  readonly postedAt: string | null
  readonly fetchedAt: string | null
  readonly freshness: Parameters<typeof freshnessChips>[0]['freshness']
  readonly source: JobSource
}

export function Freshness(props: FreshnessProps) {
  const now = useNow()
  return <ChipList chips={freshnessChips(props, now)} />
}

/**
 * Attribution and canonical listing link: on EVERY job card and detail (FR-SRC-6). The link is
 * https-only (safeExternalUrl) and opens with rel="nofollow noopener noreferrer".
 */
export function Attribution({ source, canonicalUrl }: { readonly source: JobSource; readonly canonicalUrl: string }) {
  const href = safeExternalUrl(canonicalUrl)
  return (
    <p className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-xs text-ink-muted">
      <span>
        <SafeText text={source.attributionText} max={200} />
      </span>
      <span aria-hidden="true">·</span>
      {href === null ? (
        <span>Listing link withheld (not a secure https link)</span>
      ) : (
        <a
          href={href}
          rel={UNTRUSTED_LINK_REL}
          target={UNTRUSTED_LINK_TARGET}
          referrerPolicy="no-referrer"
          className="text-signal underline underline-offset-2"
        >
          View the original listing on <SafeText text={source.name} max={100} />
          <span className="sr-only"> (opens in a new tab)</span>
        </a>
      )}
    </p>
  )
}
