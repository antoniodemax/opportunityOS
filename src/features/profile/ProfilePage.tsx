import { useCallback, useState } from 'react'
import { apiClient } from '../../api/client.ts'
import { COLLECTIONS, getProfile, type Profile } from '../../api/profile.ts'
import { DataView } from '../../components/state/DataView.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'
import { Panel } from '../../components/ui/Panel.tsx'
import { useResource } from '../../lib/useResource.ts'
import type { ResourceState } from '../../lib/viewState.ts'
import { ReauthDialog } from '../auth/ReauthDialog.tsx'
import { RequireVerified } from '../auth/RequireVerified.tsx'
import { FactCollection } from './FactCollection.tsx'
import { PreferencesForm } from './PreferencesForm.tsx'
import type { OnReauthNeeded } from './profileForms.ts'

export function ProfilePage() {
  return (
    <>
      <PageHeader index="03" kicker="Your record" title="Profile">
        The facts you enter about your skills, experience and preferences. Only facts you entered or confirmed are used
        for matching. Nothing here is required; missing facts only make matching less precise.
      </PageHeader>
      <RequireVerified>
        <ProfileContent />
      </RequireVerified>
    </>
  )
}

function ProfileContent() {
  const load = useCallback((signal: AbortSignal) => getProfile(apiClient, signal), [])
  const resource = useResource(load)
  // After a successful PATCH the server's answer replaces the loaded copy (no refetch flicker).
  const [saved, setSaved] = useState<{ readonly profile: Profile; readonly at: number } | null>(null)
  const [pendingRetry, setPendingRetry] = useState<(() => void) | null>(null)
  const state: ResourceState<Profile> = saved === null ? resource.state : { status: 'success', data: saved.profile, receivedAt: saved.at }
  const onReauthNeeded: OnReauthNeeded = useCallback((retry) => setPendingRetry(() => retry), [])

  return (
    <div className="space-y-8">
      <DataView
        resource={state}
        rules={{ isEmpty: () => false }}
        subject="your profile"
        onRetry={() => {
          setSaved(null)
          resource.retry()
        }}
        empty={null}
      >
        {(profile) => (
          <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_18rem]">
            <Panel label="Preferences" heading="What you are looking for">
              <PreferencesForm profile={profile} onSaved={(profile) => setSaved({ profile, at: Date.now() })} onReauthNeeded={onReauthNeeded} />
            </Panel>
            <CompletenessPanel profile={profile} />
          </div>
        )}
      </DataView>
      {COLLECTIONS.map((collection) => (
        <FactCollection key={collection} collection={collection} onReauthNeeded={onReauthNeeded} />
      ))}
      <ReauthDialog
        open={pendingRetry !== null}
        onCancel={() => setPendingRetry(null)}
        onConfirmed={() => {
          const retry = pendingRetry
          setPendingRetry(null)
          retry?.()
        }}
      />
    </div>
  )
}

const FIELD_LABELS: Readonly<Record<string, string>> = {
  skills: 'Skills',
  experiences: 'Experience',
  educations: 'Education',
  projects: 'Projects',
  credentials: 'Credentials',
  links: 'Links',
  seniority: 'Seniority',
  role_preferences: 'Roles you want',
  work_arrangements: 'Accepted work arrangements',
  salary: 'Salary expectation',
  salary_min: 'Salary expectation',
  current_country: 'Current country',
  target_countries: 'Target countries',
  relocation: 'Relocation',
  sponsorship_needed: 'Sponsorship need',
  languages: 'Languages',
}

/** FR-PROF-4: lists what is missing and its effect on matching. Never blocks anything. */
function CompletenessPanel({ profile }: { readonly profile: Profile }) {
  return (
    <section aria-labelledby="completeness-heading" className="rounded-panel border border-line bg-surface-sunk p-5">
      <p className="label mb-2">Completeness</p>
      <h2 id="completeness-heading" className="mb-3 font-display text-lg font-semibold text-ink">
        What matching cannot see
      </h2>
      {profile.missing.length === 0 ? (
        <p className="text-sm text-ink-muted">The server reports nothing missing that affects matching.</p>
      ) : (
        <ul className="space-y-3 text-sm">
          {profile.missing.map((item) => (
            <li key={item.field}>
              <p className="font-semibold text-ink">{FIELD_LABELS[item.field] ?? item.field.replace(/_/g, ' ')}</p>
              {item.impact !== '' && <p className="text-ink-muted">{item.impact}</p>}
            </li>
          ))}
        </ul>
      )}
      <p className="mt-4 text-xs text-ink-faint">This list never blocks you; it only explains where fit or eligibility will be "not scored" or "unknown".</p>
      {profile.profileRevision !== null && <p className="mt-2 font-mono text-xs text-ink-faint">Profile revision {profile.profileRevision}</p>}
    </section>
  )
}
