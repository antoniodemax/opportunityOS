import type { JobListItem, JobState } from '../../api/jobs.ts'
import { Link } from '../../app/Link.tsx'
import { SafeText } from '../../components/content/SafeContent.tsx'
import { Attribution, Freshness, ToneChip } from './JobBits.tsx'
import { JobStateActions } from './JobStateActions.tsx'
import {
  arrangementLabel,
  eligibilitySummaryDisplay,
  fitHeadline,
  formatSalary,
  highFitWarning,
  sponsorshipLine,
} from './matchDisplay.ts'

interface JobCardProps {
  readonly job: JobListItem
  readonly onStateChange: (state: JobState) => void
}

/**
 * One listing. All job strings are untrusted and go through <SafeText>. No image element is
 * sourced from job data (D10). Fit and eligibility are shown side by side, never combined.
 */
export function JobCard({ job, onStateChange }: JobCardProps) {
  const total = job.fit === null ? null : job.fit.scoredCount + job.fit.unscored.length
  const fit = fitHeadline(job.fit?.score ?? null, job.fit?.scoredCount ?? 0, total, job.fitUnavailable)
  const eligibility = eligibilitySummaryDisplay(job.eligibilitySummary)
  const warning = highFitWarning(job.fit?.score ?? null, job.eligibilitySummary)
  const salary = formatSalary(job.salary)
  const titleId = `job-${job.id}-title`

  if (job.state.dismissed) {
    return (
      <article aria-labelledby={titleId} className="rounded-panel border border-dashed border-line bg-surface-sunk p-4">
        <p id={titleId} className="text-sm text-ink-muted">
          Dismissed: <SafeText text={job.title} max={200} /> at <SafeText text={job.company} max={120} />
        </p>
        <div className="mt-2">
          <JobStateActions jobId={job.id} jobTitle={job.title} state={job.state} onChange={onStateChange} />
        </div>
        <div className="mt-2">
          <Attribution source={job.source} canonicalUrl={job.canonicalUrl} />
        </div>
      </article>
    )
  }

  return (
    <article aria-labelledby={titleId} className="space-y-3 rounded-panel border border-line bg-surface p-4 sm:p-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <h2 id={titleId} className="font-display text-lg leading-snug font-semibold text-ink">
            <Link to={`/opportunities/${job.id}`} className="hover:text-signal hover:underline">
              <SafeText text={job.title} max={200} />
            </Link>
          </h2>
          <p className="text-sm text-ink-muted">
            <SafeText text={job.company} max={120} />
            {job.locations.length > 0 && (
              <>
                {' · '}
                <SafeText text={job.locations.join('; ')} max={160} />
              </>
            )}
          </p>
        </div>
        <dl className="flex shrink-0 flex-wrap gap-2 sm:flex-col sm:items-end">
          <div>
            <dt className="sr-only">Fit</dt>
            <dd>
              <ToneChip tone={job.fit?.score === null || job.fit === null || job.fitUnavailable ? 'neutral' : 'info'}>{fit.label}</ToneChip>
            </dd>
          </div>
          <div>
            <dt className="sr-only">Eligibility</dt>
            <dd>
              <ToneChip tone={eligibility.tone}>{eligibility.label}</ToneChip>
            </dd>
          </div>
        </dl>
      </div>

      <ul className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-ink">
        <li>{arrangementLabel(job.workArrangement, job.countryRestrictions)}</li>
        <li>{salary === null ? 'Salary not stated' : salary}</li>
        <li>{sponsorshipLine(job.sponsorshipStatus)}</li>
      </ul>
      <p className="text-xs text-ink-muted">{fit.detail}</p>
      {warning !== null && (
        <p className="rounded-[3px] border border-warn/50 bg-warn-wash px-3 py-2 text-sm text-ink">
          <span className="label mr-2 text-warn">Check</span>
          {warning}
        </p>
      )}
      <Freshness postedAt={job.postedAt} fetchedAt={job.fetchedAt} freshness={job.freshness} source={job.source} />
      <div className="flex flex-col gap-3 border-t border-line pt-3 sm:flex-row sm:items-center sm:justify-between">
        <Attribution source={job.source} canonicalUrl={job.canonicalUrl} />
        <JobStateActions jobId={job.id} jobTitle={job.title} state={job.state} onChange={onStateChange} />
      </div>
    </article>
  )
}
