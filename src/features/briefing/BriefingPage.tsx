import { Link } from '../../app/Link.tsx'
import { DataView } from '../../components/state/DataView.tsx'
import { EmptyState } from '../../components/state/EmptyState.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'
import { Panel } from '../../components/ui/Panel.tsx'
import { ServerStatusReadout } from '../system/ServerStatusReadout.tsx'
import { useFeatures } from '../system/featuresContext.ts'

const PRINCIPLES = [
  {
    index: 'A',
    title: 'Research and rank',
    body: 'Listings are gathered from licensed sources, then ranked against your profile with every factor shown.',
  },
  {
    index: 'B',
    title: 'Explain, never guess',
    body: 'A fit score measures overlap with your profile; it does not predict being hired. Missing facts are marked as not scored.',
  },
  {
    index: 'C',
    title: 'You approve',
    body: 'Nothing is submitted in your name without your explicit, job-specific approval. Opening a page is not applying.',
  },
] as const

export function BriefingPage() {
  const { state, retry } = useFeatures()

  return (
    <>
      <PageHeader index="01" kicker="Command center" title="Briefing">
        Your career and technology intelligence, in one place. This page shows only what the server reports right
        now: no sample listings, no invented numbers.
      </PageHeader>

      <div className="grid items-start gap-6 xl:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
        <div className="space-y-6">
          <Panel id="opportunities-summary" label="02 / Opportunities" heading="Latest opportunities">
            <EmptyState title="No opportunities to brief yet.">
              <p>
                Job discovery is not connected in this build, so there is nothing to rank. When it is, new listings
                appear here with their source, age and fit.
              </p>
            </EmptyState>
            <p className="mt-4 text-sm">
              <Link to="/opportunities" className="font-mono text-xs uppercase tracking-[0.12em] text-ink underline underline-offset-4 hover:text-signal">
                Go to opportunities
              </Link>
            </p>
          </Panel>

          <section aria-labelledby="principles-heading">
            <h2 id="principles-heading" className="label mb-3">
              Operating principles
            </h2>
            <ol className="grid gap-px overflow-hidden rounded-panel border border-line bg-line sm:grid-cols-3">
              {PRINCIPLES.map((principle) => (
                <li key={principle.index} className="bg-surface p-5">
                  <p className="font-mono text-xs text-signal">{principle.index}</p>
                  <p className="mt-2 font-display text-lg font-semibold text-ink">{principle.title}</p>
                  <p className="mt-1.5 text-sm leading-relaxed text-ink-muted">{principle.body}</p>
                </li>
              ))}
            </ol>
          </section>
        </div>

        <Panel id="server-status" label="Live · GET /api/v1/meta/features" heading="Server capabilities">
          <DataView
            resource={state}
            rules={{ isEmpty: () => false }}
            subject="server capabilities"
            empty={null}
            onRetry={retry}
          >
            {(features) => <ServerStatusReadout features={features} />}
          </DataView>
        </Panel>
      </div>
    </>
  )
}
