import { NotYetAvailable } from '../../components/ui/NotYetAvailable.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'

// Route guard is UX only. Admin routes are enforced server-side (not mounted unless enabled,
// admin role plus recent re-auth on every write; API_SPEC 7).
export function AdminPage() {
  return (
    <>
      <PageHeader index="05" kicker="Operations" title="Administration">
        Source health, reports and takedowns for the server operator.
      </PageHeader>
      <NotYetAvailable title="The admin interface is not available in this build.">
        <p>Administration is done through the operator command line until the admin screens ship.</p>
      </NotYetAvailable>
    </>
  )
}
