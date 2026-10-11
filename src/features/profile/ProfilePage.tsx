import { NotYetAvailable } from '../../components/ui/NotYetAvailable.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'

export function ProfilePage() {
  return (
    <>
      <PageHeader index="03" kicker="Your record" title="Profile">
        The facts you enter about your skills, experience and preferences. Only facts you entered or confirmed are
        used for matching.
      </PageHeader>
      <NotYetAvailable title="Profile editing is not available yet.">
        <p>Sign-in and profile screens arrive in the next build.</p>
      </NotYetAvailable>
    </>
  )
}
