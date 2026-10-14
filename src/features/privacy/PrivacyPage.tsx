import { useCallback, useEffect, useRef, useState } from 'react'
import { apiClient } from '../../api/client.ts'
import { emailAvailability } from '../../api/meta.ts'
import { getPolicyAcceptances, type DeletionRequested, type PolicyAcceptance } from '../../api/privacy.ts'
import { Link } from '../../app/Link.tsx'
import { policyFromPath } from '../../app/routes.ts'
import { DataView } from '../../components/state/DataView.tsx'
import { EmptyState } from '../../components/state/EmptyState.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'
import { Panel } from '../../components/ui/Panel.tsx'
import { useResource } from '../../lib/useResource.ts'
import { ReauthDialog } from '../auth/ReauthDialog.tsx'
import { RequireVerified } from '../auth/RequireVerified.tsx'
import { useSession } from '../auth/sessionContext.ts'
import { useFeatures } from '../system/featuresContext.ts'
import { DeletionPanel } from './DeletionPanel.tsx'
import { ExportPanel } from './ExportPanel.tsx'
import { deletionEmailCopy, formatDateTime, policyKindLabel, type OnReauthNeeded } from './privacyLogic.ts'

export function PrivacyPage() {
  const { refresh } = useSession()
  // Held above RequireVerified: after deletion the session is gone, and the confirmation must
  // survive the session check flipping to "signed out".
  const [deleted, setDeleted] = useState<DeletionRequested | null>(null)
  const onDeleted = useCallback(
    (deletion: DeletionRequested) => {
      apiClient.setCsrfToken(null)
      setDeleted(deletion)
      refresh() // the server revoked every session and cleared the cookie; re-check (signs out)
    },
    [refresh],
  )

  return (
    <>
      <PageHeader index="04" kicker="Your data" title="Privacy and data">
        Download everything held about you, delete your account, and see which policy versions you accepted. Export and
        deletion may ask you to confirm your password.
      </PageHeader>
      {deleted === null ? (
        <RequireVerified>
          <PrivacyContent onDeleted={onDeleted} />
        </RequireVerified>
      ) : (
        <DeletionRequestedNotice deletion={deleted} />
      )}
    </>
  )
}

function PrivacyContent({ onDeleted }: { readonly onDeleted: (deletion: DeletionRequested) => void }) {
  const [reauth, setReauth] = useState<{ readonly reason: string; readonly retry: () => void; readonly cancelled: () => void } | null>(
    null,
  )
  // One re-auth slot: a second request while the dialog is open is ignored (never overwrites
  // the first retry); the panels are also locked while either action runs or the dialog is open.
  const onReauthNeeded: OnReauthNeeded = useCallback(
    (reason, retry, cancelled) => setReauth((current) => current ?? { reason, retry, cancelled }),
    [],
  )
  const [exportPending, setExportPending] = useState(false)
  const [deletePending, setDeletePending] = useState(false)
  const reauthOpen = reauth !== null

  return (
    <div className="space-y-8">
      <div className="grid gap-6 xl:grid-cols-2">
        <ExportPanel onReauthNeeded={onReauthNeeded} locked={reauthOpen || deletePending} onPendingChange={setExportPending} />
        <DeletionPanel
          onReauthNeeded={onReauthNeeded}
          onDeleted={onDeleted}
          locked={reauthOpen || exportPending}
          onPendingChange={setDeletePending}
        />
      </div>
      <AcceptanceHistory />
      <ReauthDialog
        open={reauth !== null}
        {...(reauth === null ? {} : { reason: reauth.reason })}
        onCancel={() => {
          const cancelled = reauth?.cancelled
          setReauth(null)
          cancelled?.()
        }}
        onConfirmed={() => {
          const retry = reauth?.retry
          setReauth(null)
          retry?.()
        }}
      />
    </div>
  )
}

/** EP-PRIV-06: the versions this account accepted, newest first (FR-PRIV-3.2). */
function AcceptanceHistory() {
  const load = useCallback((signal: AbortSignal) => getPolicyAcceptances(apiClient, signal), [])
  const resource = useResource(load)
  return (
    <Panel id="acceptances" label="Policies" heading="Policy acceptance history">
      <DataView
        resource={resource.state}
        rules={{ isEmpty: (items) => items.length === 0 }}
        subject="your policy acceptance history"
        onRetry={resource.retry}
        empty={<EmptyState title="No policy acceptances are recorded for this account." />}
      >
        {(items) => <AcceptanceList items={items} />}
      </DataView>
    </Panel>
  )
}

function AcceptanceList({ items }: { readonly items: readonly PolicyAcceptance[] }) {
  const newestFirst = [...items].reverse()
  return (
    <ol className="divide-y divide-line border-y border-line">
      {newestFirst.map((item) => {
        const path = `/policies/${item.kind}/${item.version}`
        const readable = policyFromPath(path) !== null
        return (
          <li key={`${item.kind}:${item.version}:${item.acceptedAt}`} className="grid gap-1 py-3 text-sm sm:grid-cols-[12rem_minmax(0,1fr)] sm:gap-4">
            <div>
              <p className="font-semibold text-ink">{policyKindLabel(item.kind)}</p>
              <p className="font-mono text-xs text-ink-muted">version {item.version}</p>
            </div>
            <div className="min-w-0 space-y-1">
              <p className="text-ink">
                Accepted <time dateTime={item.acceptedAt}>{formatDateTime(item.acceptedAt)}</time>
              </p>
              <p className="font-mono text-xs text-ink-faint">
                <span className="label mr-2">SHA-256</span>
                <code className="break-all">{item.contentHash}</code>
              </p>
              {readable && (
                <Link to={path} className="text-signal underline underline-offset-2">
                  Read this version
                </Link>
              )}
            </div>
          </li>
        )
      })}
    </ol>
  )
}

/** Shown after EP-PRIV-04 succeeded: the session is gone, so this is a signed-out state. */
function DeletionRequestedNotice({ deletion }: { readonly deletion: DeletionRequested }) {
  const heading = useRef<HTMLHeadingElement>(null)
  const email = emailAvailability(useFeatures().state)
  useEffect(() => heading.current?.focus(), [])
  return (
    <section aria-labelledby="deletion-requested-heading" className="ticked max-w-2xl rounded-panel border border-line bg-surface p-5 sm:p-6">
      <p className="label mb-2">
        <span aria-hidden="true" className="mr-2 inline-block size-1.5 rounded-full bg-info align-middle" />
        Deletion queued
      </p>
      <h2
        id="deletion-requested-heading"
        ref={heading}
        tabIndex={-1}
        className="mb-4 font-display text-xl font-semibold text-ink outline-none"
      >
        Your account is queued for deletion
      </h2>
      <div className="max-w-prose space-y-3 text-sm text-ink-muted">
        <p>
          You were signed out on every device, including this one. The account and its data will be deleted no earlier
          than <time dateTime={deletion.expectedBy} className="font-semibold text-ink">{formatDateTime(deletion.expectedBy)}</time>.
        </p>
        <p>{deletionEmailCopy(email, 'after')}</p>
      </div>
      <p className="mt-5 text-sm">
        <Link to="/" className="text-signal underline underline-offset-2">
          Go to the start page
        </Link>
      </p>
    </section>
  )
}
