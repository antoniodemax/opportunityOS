import { useEffect, useRef, useState } from 'react'
import { apiClient } from '../../api/client.ts'
import { getDeletionStatus, type DeletionStatus } from '../../api/privacy.ts'
import { Link } from '../../app/Link.tsx'
import { LoadingState } from '../../components/state/LoadingState.tsx'
import { Button } from '../../components/ui/Button.tsx'
import { FormError } from '../../components/ui/Field.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'
import { useSubmit } from '../../lib/useSubmit.ts'
import { useFragmentToken } from '../auth/useFragmentToken.ts'
import { deletionStatusCopy, formatDateTime, statusAfterCheck, statusLinkErrorKind } from './privacyLogic.ts'

const STATUS_TONE: Record<DeletionStatus, string> = {
  queued: 'bg-info',
  purging: 'bg-warn',
  completed: 'bg-ok',
  cancelled: 'bg-ink-faint',
}

/**
 * Public landing page of the emailed link `/deletion-status#token=...` (EP-PRIV-05). The token
 * is read from the fragment once, removed from the URL and history entry, kept in this
 * component's memory only and posted in the JSON body. No session is needed (or exists).
 */
export function DeletionStatusPage() {
  const fragment = useFragmentToken()
  const submit = useSubmit()
  const [status, setStatus] = useState<DeletionStatus | null>(null)
  const [checkedAt, setCheckedAt] = useState<string | null>(null)
  const started = useRef(false)

  function check(token: string) {
    void submit.run(() => getDeletionStatus(apiClient, token)).then((result) => {
      setStatus((previous) =>
        statusAfterCheck(previous, result.ok ? { ok: true, status: result.value.status } : { ok: false, error: result.error }),
      )
      if (result.ok) setCheckedAt(new Date().toISOString())
    })
  }

  useEffect(() => {
    if (fragment.status !== 'present' || started.current) return
    started.current = true
    check(fragment.token)
    // One-shot: re-running on check's identity would re-post.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fragment])

  const errorKind = submit.error === null ? null : statusLinkErrorKind(submit.error)
  const copy = status === null ? null : deletionStatusCopy(status)

  return (
    <>
      <PageHeader index="00" kicker="Your data" title="Account deletion status">
        The status of an account deletion request, from the private link we emailed when it was made.
      </PageHeader>
      <div className="max-w-xl space-y-6">
        {(fragment.status === 'reading' || (fragment.status === 'present' && submit.pending && status === null)) && (
          <LoadingState label="the deletion status" />
        )}

        {/* Always mounted, so screen readers announce the first result and link messages too. */}
        <div role="status" aria-live="polite" className="space-y-6 empty:hidden">
          {copy !== null && status !== null && (
            <section aria-labelledby="deletion-status-heading" className="ticked rounded-panel border border-line bg-surface p-5 sm:p-6">
              <p className="label mb-2">Request status</p>
              <h2 id="deletion-status-heading" className="mb-4 font-display text-xl font-semibold text-ink">
                {copy.title}
              </h2>
              <p className="flex items-center gap-2 font-mono text-xs uppercase tracking-[0.12em] text-ink-muted">
                <span aria-hidden="true" className={`size-2 rounded-full ${STATUS_TONE[status]}`} />
                {status}
              </p>
              <p className="mt-3 max-w-prose text-sm text-ink-muted">{copy.body}</p>
              {checkedAt !== null && (
                <p className="mt-2 font-mono text-xs text-ink-faint">
                  Checked <time dateTime={checkedAt}>{formatDateTime(checkedAt)}</time>
                </p>
              )}
            </section>
          )}

          {fragment.status === 'missing' && (
            <p className="text-ink">This status link is incomplete. Open the link from the email again.</p>
          )}

          {errorKind === 'invalid_link' && (
            <p className="text-ink">
              This status link is invalid or has expired. Status links stay valid for a limited time after the request.
            </p>
          )}
        </div>

        {/* Outside the live region: its "Checking…" label must not be announced as a result. */}
        {fragment.status === 'present' && status !== null && status !== 'completed' && status !== 'cancelled' && (
          <Button variant="quiet" onClick={() => check(fragment.token)} disabled={submit.pending}>
            {submit.pending ? 'Checking…' : 'Check again'}
          </Button>
        )}

        {errorKind === 'rate_limited' && (
          <FormError error={submit.error} message="Too many status checks from this network. Wait a while, then open the link again." />
        )}

        {errorKind === 'other' && (
          <div className="space-y-3">
            <FormError error={submit.error} />
            {fragment.status === 'present' && (
              <Button variant="quiet" onClick={() => check(fragment.token)} disabled={submit.pending}>
                Try again
              </Button>
            )}
          </div>
        )}

        <p className="text-sm">
          <Link to="/" className="text-signal underline underline-offset-2">
            Go to the start page
          </Link>
        </p>
      </div>
    </>
  )
}
