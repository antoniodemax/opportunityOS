import { NotYetAvailable } from '../../components/ui/NotYetAvailable.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'

export function PrivacyPage() {
  return (
    <>
      <PageHeader index="04" kicker="Your data" title="Privacy and data">
        Export everything held about you, or delete your account. Both require you to confirm your password first.
      </PageHeader>
      <NotYetAvailable title="Data export and account deletion are not available yet.">
        <p>No account data exists in this build, so there is nothing to export or delete.</p>
      </NotYetAvailable>
    </>
  )
}
