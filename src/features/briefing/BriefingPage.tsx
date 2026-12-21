import { useCallback } from 'react'
import { apiClient } from '../../api/client.ts'
import { listJobs, type JobListItem, type JobListPage } from '../../api/jobs.ts'
import { getProfile, type Profile } from '../../api/profile.ts'
import { Link } from '../../app/Link.tsx'
import { SafeText } from '../../components/content/SafeContent.tsx'
import { DataView } from '../../components/state/DataView.tsx'
import { EmptyState } from '../../components/state/EmptyState.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'
import { useResource } from '../../lib/useResource.ts'
import { useSession } from '../auth/sessionContext.ts'
import { ToneChip } from '../jobs/JobBits.tsx'
import { DEFAULT_FILTERS, filtersToApiQuery } from '../jobs/filters.ts'
import { arrangementLabel, eligibilitySummaryDisplay, formatSalary, HIGH_FIT_DEFAULT } from '../jobs/matchDisplay.ts'

const STEPS = [
  { title: 'Find', body: 'Jobs from Kenya, East Africa and remote-friendly companies, gathered in one list.' },
  { title: 'Explain', body: 'Each match shows which skills overlap, what is missing and whether you can apply from where you live.' },
  { title: 'You decide', body: 'Nothing is ever submitted for you. Opening a job page is not applying.' },
] as const

const linkClass = 'inline-flex min-h-10 items-center rounded-lg text-sm font-semibold text-signal hover:underline underline-offset-4'

function ScoreRing({ score, size = 'lg' }: { readonly score: number | null; readonly size?: 'lg' | 'sm' }) {
  const value = score ?? 0
  const r = 15.5
  const c = 2 * Math.PI * r
  const strong = value >= HIGH_FIT_DEFAULT
  const box = size === 'lg' ? 'size-24' : 'size-11'
  return (
    <div className={`relative grid shrink-0 place-items-center ${box}`}>
      <svg viewBox="0 0 36 36" aria-hidden="true" className="absolute inset-0 -rotate-90">
        <circle cx="18" cy="18" r={r} fill="none" stroke="var(--line)" strokeWidth="3" />
        <circle
          cx="18"
          cy="18"
          r={r}
          fill="none"
          stroke={strong ? 'var(--signal)' : 'var(--sun)'}
          strokeWidth="3"
          strokeLinecap="round"
          strokeDasharray={`${(value / 100) * c} ${c}`}
        />
      </svg>
      <span className={size === 'lg' ? 'text-2xl font-bold text-ink' : 'text-xs font-bold text-ink'}>
        {score === null ? '–' : Math.round(score)}
        <span className="sr-only"> out of 100 fit</span>
      </span>
    </div>
  )
}

function Stat({ value, label, hint }: { readonly value: number; readonly label: string; readonly hint: string }) {
  return (
    <div className="ticked rounded-panel border border-line bg-surface p-3 sm:p-5">
      <p className="text-xs font-medium text-ink-muted sm:text-sm">{label}</p>
      <p className="mt-1 text-2xl font-bold tracking-[-0.02em] text-ink sm:text-3xl">{value}</p>
      <p className="mt-1 hidden text-sm text-ink-faint sm:block">{hint}</p>
    </div>
  )
}

function TopMatch({ job }: { readonly job: JobListItem }) {
  const eligibility = eligibilitySummaryDisplay(job.eligibilitySummary)
  const salary = formatSalary(job.salary)
  return (
    <section
      aria-labelledby="top-match-heading"
      className="ticked relative overflow-hidden rounded-panel border border-line bg-surface p-6 sm:p-7"
    >
      <span aria-hidden="true" className="absolute inset-y-0 left-0 w-1 bg-sun" />
      <h2 id="top-match-heading" className="text-sm font-semibold text-ink-muted">
        Your best match right now
      </h2>
      <div className="mt-4 flex flex-col gap-6 sm:flex-row sm:items-center">
        <ScoreRing score={job.fit?.score ?? null} />
        <div className="min-w-0 flex-1">
          <p className="text-xl leading-snug font-bold tracking-[-0.01em] text-ink sm:text-2xl">
            <SafeText text={job.title} max={200} />
          </p>
          <p className="mt-1 text-ink-muted">
            <SafeText text={job.company} max={120} />
            {job.locations[0] !== undefined && (
              <>
                {', '}
                <SafeText text={job.locations[0]} max={120} />
              </>
            )}
          </p>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <ToneChip tone={eligibility.tone}>{eligibility.label}</ToneChip>
            <ToneChip tone="neutral">{arrangementLabel(job.workArrangement, job.countryRestrictions)}</ToneChip>
            {salary !== null && <ToneChip tone="neutral">{salary}</ToneChip>}
          </div>
        </div>
        <div className="flex flex-col gap-2 sm:items-end">
          <Link
            to={`/opportunities/${job.id}`}
            className="inline-flex min-h-11 items-center justify-center rounded-lg bg-signal px-4 text-sm font-semibold text-signal-ink hover:brightness-110"
          >
            See why it matches
          </Link>
        </div>
      </div>
    </section>
  )
}

function MatchRow({ job }: { readonly job: JobListItem }) {
  const eligibility = eligibilitySummaryDisplay(job.eligibilitySummary)
  return (
    <li>
      <Link
        to={`/opportunities/${job.id}`}
        className="flex items-center gap-4 rounded-lg px-3 py-3 hover:bg-surface-sunk"
      >
        <ScoreRing score={job.fit?.score ?? null} size="sm" />
        <span className="min-w-0 flex-1">
          <span className="block truncate font-semibold text-ink">
            <SafeText text={job.title} max={200} />
          </span>
          <span className="block truncate text-sm text-ink-muted">
            <SafeText text={job.company} max={120} />
            {', '}
            {arrangementLabel(job.workArrangement, job.countryRestrictions)}
          </span>
        </span>
        <span className="hidden sm:block">
          <ToneChip tone={eligibility.tone}>{eligibility.label}</ToneChip>
        </span>
      </Link>
    </li>
  )
}

function ProfileStrength({ profile }: { readonly profile: Profile }) {
  const filled = Object.values(profile.counts).filter((n) => n > 0).length
  const total = Math.max(Object.keys(profile.counts).length, 1)
  const pct = Math.round((filled / total) * 100)
  return (
    <>
      <div className="flex items-baseline justify-between">
        <p className="text-3xl font-bold text-ink">{pct}%</p>
        <p className="text-sm text-ink-muted">
          {filled} of {total} sections filled
        </p>
      </div>
      <svg viewBox="0 0 100 2" preserveAspectRatio="none" aria-hidden="true" className="mt-3 h-2 w-full overflow-hidden rounded-full">
        <rect width="100" height="2" fill="var(--surface-sunk)" />
        <rect width={pct} height="2" fill="var(--signal)" />
      </svg>
      {profile.missing.length > 0 && (
        <ul className="mt-4 space-y-2 text-sm text-ink-muted">
          {profile.missing.slice(0, 3).map((item) => (
            <li key={item.field} className="flex gap-2">
              <span aria-hidden="true" className="mt-1.5 size-1.5 shrink-0 rounded-full bg-sun" />
              <span>{item.impact === '' ? `Add ${item.field}` : item.impact}</span>
            </li>
          ))}
        </ul>
      )}
      <p className="mt-3">
        <Link to="/profile" className={linkClass}>
          Complete your profile
        </Link>
      </p>
    </>
  )
}

function Dashboard() {
  const loadJobs = useCallback(
    (signal: AbortSignal) => listJobs(apiClient, filtersToApiQuery(DEFAULT_FILTERS, null, 25), signal),
    [],
  )
  const loadProfile = useCallback((signal: AbortSignal) => getProfile(apiClient, signal), [])
  const jobs = useResource<JobListPage>(loadJobs)
  const profile = useResource<Profile>(loadProfile)
  const name = profile.state.status === 'success' ? profile.state.data.preferences.displayName : null
  const first = name?.split(' ')[0]

  return (
    <>
      <PageHeader index="01" kicker="Overview" title={first === undefined ? 'Welcome back' : `Welcome back, ${first}`}>
        Here is where your job search stands today.
      </PageHeader>

      <DataView
        resource={jobs.state}
        rules={{ isEmpty: (page) => page.items.length === 0 }}
        subject="your matches"
        onRetry={jobs.retry}
        empty={
          <EmptyState title="No jobs to show yet.">
            <p>When jobs are available they appear here, ranked by how well they fit your profile.</p>
          </EmptyState>
        }
      >
        {(page) => {
          const ranked = [...page.items].sort((a, b) => (b.fit?.score ?? -1) - (a.fit?.score ?? -1))
          const strong = ranked.filter((j) => (j.fit?.score ?? 0) >= HIGH_FIT_DEFAULT && j.eligibilitySummary === 'eligible')
          const best = strong[0] ?? ranked[0]
          const rest = ranked.filter((j) => j !== best).slice(0, 5)
          const saved = page.items.filter((j) => j.state.saved).length
          return (
            <div className="space-y-6">
              <div className="grid grid-cols-3 gap-3 sm:gap-4">
                <Stat value={page.approxTotal ?? page.items.length} label="Open matches" hint="Jobs you have not dismissed" />
                <Stat value={strong.length} label="Strong fits" hint={`Score ${HIGH_FIT_DEFAULT}+ and you can apply`} />
                <Stat value={saved} label="Saved" hint="Jobs you marked to revisit" />
              </div>

              {best !== undefined && <TopMatch job={best} />}

              <div className="grid grid-cols-1 items-start gap-6 xl:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
                <section aria-labelledby="more-heading" className="ticked min-w-0 rounded-panel border border-line bg-surface p-3 sm:p-4">
                  <div className="flex flex-wrap items-center justify-between gap-x-4 px-3 pt-1 pb-2">
                    <h2 id="more-heading" className="font-semibold text-ink">
                      More matches
                    </h2>
                    <Link to="/opportunities" className={linkClass}>
                      Browse all jobs
                    </Link>
                  </div>
                  <ul className="divide-y divide-line">
                    {rest.map((job) => (
                      <MatchRow key={job.id} job={job} />
                    ))}
                  </ul>
                </section>

                <div className="space-y-6">
                  <section aria-labelledby="strength-heading" className="ticked rounded-panel border border-line bg-surface p-5">
                    <h2 id="strength-heading" className="mb-3 font-semibold text-ink">
                      Profile strength
                    </h2>
                    <DataView
                      resource={profile.state}
                      rules={{ isEmpty: () => false }}
                      subject="your profile"
                      empty={null}
                      onRetry={profile.retry}
                    >
                      {(data) => <ProfileStrength profile={data} />}
                    </DataView>
                  </section>
                  <HowItWorks />
                </div>
              </div>
            </div>
          )
        }}
      </DataView>
    </>
  )
}

function HowItWorks() {
  return (
    <section aria-labelledby="how-heading" className="rounded-panel border border-line bg-surface-sunk p-5">
      <h2 id="how-heading" className="mb-3 font-semibold text-ink">
        How it works
      </h2>
      <ol className="space-y-3">
        {STEPS.map((step, i) => (
          <li key={step.title} className="flex gap-3">
            <span aria-hidden="true" className="grid size-6 shrink-0 place-items-center rounded-full bg-signal-wash text-xs font-bold text-signal">
              {i + 1}
            </span>
            <span className="text-sm text-ink-muted">
              <span className="font-semibold text-ink">{step.title}.</span> {step.body}
            </span>
          </li>
        ))}
      </ol>
    </section>
  )
}

export function BriefingPage() {
  const { state } = useSession()
  if (state.status === 'signed_in') return <Dashboard />

  return (
    <>
      <PageHeader index="01" kicker="Overview" title="Your job search, organised">
        Opportunity OS finds jobs in Kenya, East Africa and remote roles, ranks them against your profile and explains
        every match. You stay in control of every application.
      </PageHeader>
      <div className="grid items-start gap-6 lg:grid-cols-2">
        <div className="ticked rounded-panel border border-line bg-surface p-6">
          <p className="text-ink-muted">Sign in to see your matches, saved jobs and profile strength.</p>
          <p className="mt-4">
            <Link
              to="/sign-in"
              className="inline-flex min-h-11 items-center rounded-lg bg-signal px-4 text-sm font-semibold text-signal-ink hover:brightness-110"
            >
              Sign in
            </Link>
          </p>
        </div>
        <HowItWorks />
      </div>
    </>
  )
}
