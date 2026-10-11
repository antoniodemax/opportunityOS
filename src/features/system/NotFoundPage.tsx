import { Link } from '../../app/Link.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'

export function NotFoundPage() {
  return (
    <>
      <PageHeader index="404" kicker="No signal" title="Page not found">
        Nothing exists at this address.
      </PageHeader>
      <Link to="/" className="font-mono text-xs uppercase tracking-[0.12em] text-ink underline underline-offset-4 hover:text-signal">
        Back to the briefing
      </Link>
    </>
  )
}
