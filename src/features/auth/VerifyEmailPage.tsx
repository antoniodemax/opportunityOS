import { useEffect, useRef, useState } from 'react'
import { verifyEmail } from '../../api/auth.ts'
import { apiClient } from '../../api/client.ts'
import { Link } from '../../app/Link.tsx'
import { LoadingState } from '../../components/state/LoadingState.tsx'
import { Button } from '../../components/ui/Button.tsx'
import { FormError, FormNotice } from '../../components/ui/Field.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'
import { useSubmit } from '../../lib/useSubmit.ts'
import { ResendVerificationForm } from './ResendVerificationForm.tsx'
import { useSession } from './sessionContext.ts'
import { useFragmentToken } from './useFragmentToken.ts'

/**
 * Landing page of the emailed link `/verify-email#token=...` (EP-AUTH-02). The token is read
 * from the fragment, removed from the URL and history, and posted in the JSON body.
 */
export function VerifyEmailPage() {
  const fragment = useFragmentToken()
  const submit = useSubmit()
  const { refresh } = useSession()
  const [verified, setVerified] = useState(false)
  const started = useRef(false)

  function attempt(token: string) {
    void submit.run(() => verifyEmail(apiClient, token)).then((result) => {
      if (result.ok) {
        setVerified(true)
        // The server revokes all sessions on success (API_SPEC 3): re-check, which signs out.
        refresh()
      }
    })
  }

  useEffect(() => {
    if (fragment.status !== 'present' || started.current) return
    started.current = true
    attempt(fragment.token)
    // attempt is stable enough for a one-shot call; re-running on its identity would re-post.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fragment])

  const invalidLink = submit.error !== null && submit.error.status === 400

  return (
    <>
      <PageHeader index="00" kicker="Access" title="Verify email" />
      <div className="max-w-md space-y-6">
        {fragment.status === 'reading' || (fragment.status === 'present' && submit.pending) ? (
          <LoadingState label="verifying your email" />
        ) : null}
        {/* Always mounted, so screen readers announce the outcome when it appears. */}
        <div aria-live="polite" className="space-y-6 empty:hidden">
          {verified && (
            <FormNotice>
              Your email is verified. For your security every session was signed out;{' '}
              <Link to="/sign-in" className="text-signal underline underline-offset-2">
                sign in again
              </Link>
              .
            </FormNotice>
          )}
          {fragment.status === 'missing' && (
            <p className="text-ink">This verification link is incomplete. Open the link from the email again, or request a new one.</p>
          )}
          {invalidLink && <p className="text-ink">This verification link is invalid, has expired or was already used. Request a new one below.</p>}
        </div>
        {submit.error !== null && !invalidLink && (
          <div className="space-y-3">
            <FormError error={submit.error} />
            {fragment.status === 'present' && (
              <Button variant="quiet" onClick={() => attempt(fragment.token)} disabled={submit.pending}>
                Try again
              </Button>
            )}
          </div>
        )}
        {(fragment.status === 'missing' || invalidLink) && <ResendVerificationForm />}
      </div>
    </>
  )
}
