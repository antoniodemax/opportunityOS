import { useCallback, useState } from 'react'
import { apiClient } from '../../api/client.ts'
import { getJob, getMatch, type JobDetail, type MatchResult } from '../../api/jobs.ts'
import { Link } from '../../app/Link.tsx'
import { usePathname } from '../../app/navigation.ts'
import { jobIdFromPath } from '../../app/routes.ts'
import { SafeContent, SafeText } from '../../components/content/SafeContent.tsx'
import { DataView } from '../../components/state/DataView.tsx'
import { Button } from '../../components/ui/Button.tsx'
import { FormError } from '../../components/ui/Field.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'
import { Panel } from '../../components/ui/Panel.tsx'
import { normalizeSafeTree } from '../../lib/safeContent.ts'
import { useResource } from '../../lib/useResource.ts'
import { useSubmit } from '../../lib/useSubmit.ts'
import type { Staleness } from '../../lib/viewState.ts'
import { RequireVerified } from '../auth/RequireVerified.tsx'
import { NotFoundPage } from '../system/NotFoundPage.tsx'
import { Attribution, Freshness } from './JobBits.tsx'
import { JobStateActions } from './JobStateActions.tsx'
import { EligibilityPanel, EvidenceList, FitPanel } from './MatchPanels.tsx'
import { applyDestinationLine, arrangementLabel, formatSalary, sponsorshipLine } from './matchDisplay.ts'
import { ReportDialog } from './ReportDialog.tsx'

export function JobDetailPage() {
  const jobId = jobIdFromPath(usePathname())
  if (jobId === null) return <NotFoundPage />
  return (
    <>
      <PageHeader index="02" kicker="Discovery / Job" title="Job details" />
      <p className="-mt-4 mb-6 text-sm">
        <Link to="/opportunities" className="text-signal underline underline-offset-2">
          Back to opportunities
        </Link>
      </p>
      <RequireVerified>
        <JobDetailView key={jobId} jobId={jobId} />
      </RequireVerified>
    </>
  )
}

function JobDetailView({ jobId }: { readonly jobId: string }) {
  const load = useCallback((signal: AbortSignal) => getJob(apiClient, jobId, signal), [jobId])
  const resource = useResource(load)
  return (
    <DataView
      resource={resource.state}
      rules={{
        isEmpty: () => false,
        staleness: (job): Staleness | null => (job.source.stale ? { lastSuccessAt: job.source.lastSuccessAt } : null),
      }}
      subject="this job"
      onRetry={resource.retry}
      empty={null}
    >
      {(job) => <JobDetailBody job={job} />}
    </DataView>
  )
}

function JobDetailBody({ job: loaded }: { readonly job: JobDetail }) {
  const [job, setJob] = useState(loaded)
  const refresh = useSubmit()
  const description = normalizeSafeTree(job.description)
  const salary = formatSalary(job.salary)
  const match: MatchResult = job.match

  async function refreshMatch() {
    const result = await refresh.run(() => getMatch(apiClient, job.id))
    if (result.ok) setJob((j) => ({ ...j, match: result.value }))
  }

  return (
    <article aria-labelledby="job-title" className="space-y-6">
      <header className="space-y-3">
        <h2 id="job-title" className="font-display text-3xl leading-tight font-semibold text-ink">
          <SafeText text={job.title} max={300} />
        </h2>
        <p className="text-ink-muted">
          <SafeText text={job.company} max={200} />
          {job.locations.length > 0 && (
            <>
              {' · '}
              <SafeText text={job.locations.join('; ')} max={300} />
            </>
          )}
        </p>
        <Attribution source={job.source} canonicalUrl={job.canonicalUrl} />
        <Freshness postedAt={job.postedAt} fetchedAt={job.fetchedAt} freshness={job.freshness} source={job.source} />
        <JobStateActions jobId={job.id} jobTitle={job.title} state={job.state} onChange={(state) => setJob((j) => ({ ...j, state }))} />
      </header>

      <Panel label="At a glance" heading="Key facts" id="facts">
        <dl className="grid gap-x-6 gap-y-3 text-sm sm:grid-cols-[auto_1fr]">
          <dt className="label self-center">Arrangement</dt>
          <dd>
            {arrangementLabel(job.workArrangement, job.countryRestrictions)}
            <EvidenceList evidence={job.arrangementEvidence} />
          </dd>
          <dt className="label self-center">Salary</dt>
          <dd>{salary ?? 'Not stated in the listing'}</dd>
          <dt className="label self-center">Sponsorship</dt>
          <dd>
            {sponsorshipLine(job.sponsorship.status)}
            <EvidenceList
              evidence={
                job.sponsorship.evidenceQuote === null && job.sponsorship.evidenceUrl === null
                  ? []
                  : [{ source: 'listing', quote: job.sponsorship.evidenceQuote, url: job.sponsorship.evidenceUrl }]
              }
            />
          </dd>
          <dt className="label self-center">Applying</dt>
          <dd>
            <SafeText text={applyDestinationLine(job.applyUrl, job.canonicalUrl, job.source.name)} max={300} />
            <p className="text-xs text-ink-muted">Opening that page does not submit an application. You decide every application.</p>
          </dd>
          {job.sources.length > 1 && (
            <>
              <dt className="label self-center">Also listed by</dt>
              <dd>
                <ul>
                  {job.sources.map((s) => (
                    <li key={s.key}>
                      <SafeText text={s.name} max={100} /> (<SafeText text={s.attributionText} max={200} />)
                    </li>
                  ))}
                </ul>
              </dd>
            </>
          )}
        </dl>
      </Panel>

      <div className="grid gap-6 xl:grid-cols-2">
        <FitPanel fit={match.fit} algoVersion={match.algoVersion} profileRevision={match.profileRevision} />
        <EligibilityPanel eligibility={match.eligibility} fitScore={match.fit?.score ?? null} highFitThreshold={match.fit?.highFitThreshold ?? 70} />
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="quiet" onClick={() => void refreshMatch()} disabled={refresh.pending}>
          {refresh.pending ? 'Refreshing match…' : 'Refresh match'}
        </Button>
        <span className="text-xs text-ink-muted">Recomputes fit and eligibility against your current profile.</span>
      </div>
      <FormError error={refresh.error} />

      <Panel label="From the listing" heading="Description" id="description">
        <p className="mb-3 text-xs text-ink-muted">
          Text supplied by <SafeText text={job.source.name} max={100} />, sanitized before display. Links open the original
          site in a new tab.
        </p>
        {description.length === 0 ? (
          <p className="text-sm text-ink-muted">No description is available for this listing. Read it on the original listing page.</p>
        ) : (
          <SafeContent tree={job.description} />
        )}
      </Panel>

      <div className="flex flex-col gap-3 border-t border-line pt-4 sm:flex-row sm:items-center sm:justify-between">
        <Attribution source={job.source} canonicalUrl={job.canonicalUrl} />
        <ReportDialog jobId={job.id} />
      </div>
    </article>
  )
}
