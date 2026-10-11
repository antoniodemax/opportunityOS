import { NotYetAvailable } from '../../components/ui/NotYetAvailable.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'

export function OpportunitiesPage() {
  return (
    <>
      <PageHeader index="02" kicker="Discovery" title="Opportunities">
        Listings from licensed job sources, ranked against your profile, each with its source, age and the reasons
        behind its fit.
      </PageHeader>
      <NotYetAvailable title="Job discovery is not connected in this build.">
        <p>
          No listings are shown until a real source is connected. This page will never display sample jobs as if
          they were real.
        </p>
      </NotYetAvailable>
    </>
  )
}
