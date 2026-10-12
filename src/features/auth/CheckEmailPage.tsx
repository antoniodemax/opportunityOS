import { Link } from '../../app/Link.tsx'
import { useSearch } from '../../app/navigation.ts'
import { PageHeader } from '../../components/ui/PageHeader.tsx'
import { useFeatures } from '../system/featuresContext.ts'
import { ResendVerificationForm } from './ResendVerificationForm.tsx'
import { checkEmailCopy } from './validation.ts'

/**
 * "Check your email" after register / forgot. Never says whether an account exists. The copy
 * changes when the server reports email delivery is not configured (T14 acceptance), and says
 * so when that could not be checked. The email address is not carried in the URL.
 */
export function CheckEmailPage() {
  const search = useSearch()
  const kind = new URLSearchParams(search).get('kind') === 'forgot' ? 'forgot' : 'register'
  const { state } = useFeatures()
  const emailConfigured = state.status === 'success' ? state.data.email : state.status === 'error' ? null : undefined

  return (
    <>
      <PageHeader index="00" kicker="Access" title="Check your email" />
      <div className="max-w-md space-y-6">
        {emailConfigured === undefined ? (
          <p role="status" className="text-sm text-ink-muted">
            Checking whether this server can send email…
          </p>
        ) : (
          <p className="text-base text-ink">{checkEmailCopy(kind, emailConfigured)}</p>
        )}
        {kind === 'register' ? (
          <section aria-labelledby="resend-heading" className="space-y-3">
            <h2 id="resend-heading" className="font-display text-lg font-semibold text-ink">
              No message?
            </h2>
            <ResendVerificationForm />
          </section>
        ) : (
          <p className="text-sm">
            <Link to="/forgot-password" className="text-signal underline underline-offset-2">
              Request another reset link
            </Link>
          </p>
        )}
        <p className="text-sm">
          <Link to="/sign-in" className="text-signal underline underline-offset-2">
            Back to sign in
          </Link>
        </p>
      </div>
    </>
  )
}
