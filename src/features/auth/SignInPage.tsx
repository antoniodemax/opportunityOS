import { capabilityNotices } from '../../api/meta.ts'
import { NotYetAvailable } from '../../components/ui/NotYetAvailable.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'
import { useFeatures } from '../system/featuresContext.ts'

export function SignInPage() {
  const { state } = useFeatures()
  const registration =
    state.status === 'success' ? capabilityNotices(state.data).find((notice) => notice.id === 'registration') : undefined

  return (
    <>
      <PageHeader index="00" kicker="Access" title="Sign in" />
      <div className="space-y-4">
        <NotYetAvailable title="Accounts are not available in this build.">
          <p>Sign-in, registration and password reset arrive in the next build. No credentials are collected here.</p>
        </NotYetAvailable>
        {registration !== undefined && (
          <p className="text-sm text-ink-muted">
            <span className="label mr-2">Server reports</span>
            <strong className="font-semibold text-ink">{registration.title}.</strong> {registration.body}
          </p>
        )}
      </div>
    </>
  )
}
