import type { ReactNode } from 'react'
import { useState } from 'react'
import { SafeContent } from '../../components/content/SafeContent.tsx'
import { EmptyState } from '../../components/state/EmptyState.tsx'
import { ErrorState } from '../../components/state/ErrorState.tsx'
import { LoadingState } from '../../components/state/LoadingState.tsx'
import { PartialFailure } from '../../components/state/PartialFailure.tsx'
import { StaleBanner } from '../../components/state/StaleBanner.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'

// Reference specimens of the shared state set (FR-UX-2) and the safe renderer (FR-SRC-7).
// Every specimen is labelled as such; none of it is presented as live data.

const HOSTILE_TREE = {
  blocks: [
    { type: 'heading', level: 2, children: [{ type: 'text', text: 'Untrusted content, rendered safely' }] },
    {
      type: 'paragraph',
      children: [
        { type: 'text', text: 'Markup inside text stays text: ' },
        { type: 'strong', children: [{ type: 'text', text: '<script>alert(1)</script>' }] },
      ],
    },
    {
      type: 'list',
      ordered: false,
      items: [
        { children: [{ type: 'link', href: 'https://example.org/', children: [{ type: 'text', text: 'An https link keeps its link' }] }] },
        { children: [{ type: 'link', href: 'javascript:alert(1)', children: [{ type: 'text', text: 'A javascript: link loses its link' }] }] },
        { children: [{ type: 'image', src: 'https://tracker.example/pixel.gif' }, { type: 'text', text: 'Unknown nodes (an image) are dropped' }] },
      ],
    },
  ],
}

function Specimen({ name, children }: { readonly name: string; readonly children: ReactNode }) {
  return (
    <section aria-label={`${name} specimen`} className="space-y-2">
      <h2 className="label">{name}</h2>
      {children}
    </section>
  )
}

export function InterfaceStatesPage() {
  const [now] = useState(() => Date.now())
  const [retries, setRetries] = useState(0)
  const threeHoursAgo = new Date(now - 3 * 3_600_000).toISOString()

  return (
    <>
      <PageHeader index="99" kicker="Reference" title="Interface states">
        Every data view uses these shared states. The examples below are specimens for review; nothing on this page
        is live data.
      </PageHeader>
      <div className="grid gap-8 lg:grid-cols-2">
        <Specimen name="Loading">
          <LoadingState label="example data" />
        </Specimen>
        <Specimen name="Empty">
          <EmptyState title="Nothing matches these filters.">Clear a filter to widen the search.</EmptyState>
        </Specimen>
        <Specimen name="Stale">
          <StaleBanner subject="Example data" lastSuccessAt={threeHoursAgo} now={now} />
          <StaleBanner subject="Example data" lastSuccessAt={null} now={now} />
        </Specimen>
        <Specimen name="Partial failure">
          <PartialFailure
            items={[
              { key: 'a', label: 'Example: fit score for 2 items', reason: 'unavailable' },
              { key: 'b', label: 'Example: source health' },
            ]}
          />
        </Specimen>
        <Specimen name="Error with retry">
          <ErrorState
            title="Example data could not be loaded"
            message={`The server had a problem handling this request.${retries > 0 ? ` (Specimen retried ${retries}×.)` : ''}`}
            requestId="specimen-request-id"
            onRetry={() => setRetries((n) => n + 1)}
          />
        </Specimen>
        <Specimen name="Safe content renderer">
          <div className="rounded-panel border border-line bg-surface p-5">
            <SafeContent tree={HOSTILE_TREE} />
          </div>
        </Specimen>
      </div>
    </>
  )
}
