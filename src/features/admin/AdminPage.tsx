import { DataView } from '../../components/state/DataView.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'
import { Panel } from '../../components/ui/Panel.tsx'
import { useFeatures } from '../system/featuresContext.ts'

const CLI_OPERATIONS = [
  'Enable, disable and edit job sources',
  'Resolve job reports and take jobs down',
  'Retry dead-lettered background jobs',
  'Suspend and unsuspend accounts',
  'Cancel an account deletion request during its grace period',
] as const

// Route guard is UX only. The server does not serve an admin HTTP API in this build: admin
// routes stay unmounted until admin TOTP exists (API_SPEC 2, D8), whatever this page shows.
export function AdminPage() {
  const features = useFeatures()
  return (
    <>
      <PageHeader index="05" kicker="Operations" title="Administration">
        Source health, reports and takedowns for the server operator.
      </PageHeader>
      <Panel label="Admin access" heading="Admin operations are owner command-line only">
        <DataView
          resource={features.state}
          rules={{ isEmpty: () => false }}
          subject="the server capability report"
          onRetry={features.retry}
          empty={null}
        >
          {(report) => (
            <div className="max-w-prose space-y-4 text-sm text-ink-muted">
              <p className="flex items-center gap-2 font-mono text-xs uppercase tracking-[0.12em]">
                <span aria-hidden="true" className={`size-2 rounded-full ${report.adminApi ? 'bg-warn' : 'bg-ink-faint'}`} />
                Admin HTTP API: {report.adminApi ? 'reported enabled' : 'disabled'}
              </p>
              <p>
                {report.adminApi
                  ? 'The server reports the admin HTTP API as enabled, but this build has no admin screens.'
                  : 'The server does not offer admin operations over the web. They stay off until two-factor sign-in (TOTP) exists for admin accounts.'}{' '}
                These operations are owner command-line only, with the same checks and audit records as the web API would
                have. Some of the commands are still being built:
              </p>
              <ul className="list-outside list-[square] space-y-1 pl-5 marker:text-ink-faint">
                {CLI_OPERATIONS.map((op) => (
                  <li key={op}>{op}</li>
                ))}
              </ul>
              <p>Nothing on this page can change server state.</p>
            </div>
          )}
        </DataView>
      </Panel>
    </>
  )
}
