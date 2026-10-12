import { useCallback } from 'react'
import { getPolicyText, MAX_POLICY_TEXT, type PolicyText } from '../../api/auth.ts'
import { apiClient } from '../../api/client.ts'
import { usePathname } from '../../app/navigation.ts'
import { policyFromPath } from '../../app/routes.ts'
import { SafeText } from '../../components/content/SafeContent.tsx'
import { DataView } from '../../components/state/DataView.tsx'
import { NotYetAvailable } from '../../components/ui/NotYetAvailable.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'
import { useResource } from '../../lib/useResource.ts'
import { NotFoundPage } from '../system/NotFoundPage.tsx'
import { policyParagraphs } from './policies.ts'

const TITLES = { terms: 'Terms of Use', privacy: 'Privacy Notice' } as const

/**
 * Public policy document page (EP-PRIV-01 `url`, text from EP-PRIV-08). The text is shown as
 * plain text through SafeText; Markdown is not interpreted. A draft document carries a fixed
 * notice so it can never be mistaken for final legal text (B-09).
 */
export function PolicyPage() {
  const target = policyFromPath(usePathname())
  if (target === null) return <NotFoundPage />
  return <PolicyDocument kind={target.kind} version={target.version} />
}

function PolicyDocument({ kind, version }: { readonly kind: 'terms' | 'privacy'; readonly version: string }) {
  const load = useCallback((signal: AbortSignal) => getPolicyText(apiClient, kind, version, signal), [kind, version])
  const doc = useResource(load)
  return (
    <>
      <PageHeader index="00" kicker="Policies" title={`${TITLES[kind]}, version ${version}`} />
      <DataView
        resource={doc.state}
        rules={{ isEmpty: (d) => policyParagraphs(d.text).length === 0 }}
        subject="this policy document"
        onRetry={doc.retry}
        empty={
          <NotYetAvailable title="This document has no text.">
            <p>The server returned an empty document, so there is nothing to review.</p>
          </NotYetAvailable>
        }
      >
        {(d) => <PolicyBody doc={d} />}
      </DataView>
    </>
  )
}

function PolicyBody({ doc }: { readonly doc: PolicyText }) {
  return (
    <article className="max-w-prose space-y-4 text-[0.9375rem] leading-relaxed text-ink">
      {doc.draft ? (
        <p role="note" className="border border-signal px-4 py-3 font-semibold text-signal">
          DRAFT, not legal advice (B-09). This is placeholder text, not the final document.
        </p>
      ) : null}
      {doc.isCurrent ? null : (
        <p role="note" className="border border-line px-4 py-3 text-ink-muted">
          This is not the current version of this document.
        </p>
      )}
      {policyParagraphs(doc.text).map((paragraph, i) => (
        <p key={i}>
          <SafeText text={paragraph} max={MAX_POLICY_TEXT} />
        </p>
      ))}
      <p className="label pt-4 text-ink-muted">
        Effective {doc.effectiveAt.slice(0, 10)} · SHA-256 <span className="break-all normal-case">{doc.contentHash}</span>
      </p>
    </article>
  )
}
