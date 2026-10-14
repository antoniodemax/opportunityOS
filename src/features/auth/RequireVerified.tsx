import type { ReactNode } from 'react'
import { Link } from '../../app/Link.tsx'
import { currentPathAndSearch } from '../../app/navigation.ts'
import { ErrorState } from '../../components/state/ErrorState.tsx'
import { LoadingState } from '../../components/state/LoadingState.tsx'
import { Button } from '../../components/ui/Button.tsx'
import { Panel } from '../../components/ui/Panel.tsx'
import { signInHref } from '../../lib/nextPath.ts'
import { emailAvailability } from '../../api/meta.ts'
import { useFeatures } from '../system/featuresContext.ts'
import { PolicyGate } from './PolicyGate.tsx'
import { ResendVerificationForm } from './ResendVerificationForm.tsx'
import { useSession } from './sessionContext.ts'
import { verificationEmailCopy } from './validation.ts'

/**
 * UX gate for `verified` pages (API_SPEC 2): signed in, email verified, current policies
 * accepted. The server enforces the same rules (401 / 403 EMAIL_NOT_VERIFIED / 403
 * POLICY_ACCEPTANCE_REQUIRED); this only shows the right screen first.
 */
export function RequireVerified({ children }: { readonly children: ReactNode }) {
  const { state, refresh } = useSession()
  const features = useFeatures()

  switch (state.status) {
    case 'checking':
      return <LoadingState label="your session" />
    case 'unknown':
      return (
        <ErrorState
          title="Your session could not be checked"
          message={state.error.message}
          requestId={state.error.requestId}
          onRetry={refresh}
        />
      )
    case 'anonymous':
      return (
        <Panel label="Sign-in required" heading="Sign in to see this page">
          <p className="mb-4 max-w-prose text-sm text-ink-muted">This page shows data from your account.</p>
          <div className="flex flex-wrap gap-4 text-sm">
            <Link to={signInHref(currentPathAndSearch())} className="text-signal underline underline-offset-2">
              Sign in
            </Link>
            <Link to="/register" className="text-signal underline underline-offset-2">
              Create an account
            </Link>
          </div>
        </Panel>
      )
    case 'signed_in': {
      const { user, policyAcceptanceRequired } = state.session
      if (!user.emailVerified) {
        return (
          <Panel label="Verification required" heading="Verify your email to continue">
            <div className="max-w-md space-y-4 text-sm">
              <p className="text-ink-muted">{verificationEmailCopy(emailAvailability(features.state))}</p>
              <ResendVerificationForm initialEmail={user.email} />
              <Button variant="quiet" onClick={refresh}>
                I have verified, check again
              </Button>
            </div>
          </Panel>
        )
      }
      if (policyAcceptanceRequired) return <PolicyGate onAccepted={refresh} />
      return <>{children}</>
    }
  }
}
