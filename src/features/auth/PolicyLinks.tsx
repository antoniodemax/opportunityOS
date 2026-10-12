import type { CurrentPolicies, PolicyDoc } from '../../api/auth.ts'
import { Link } from '../../app/Link.tsx'
import { toInternalPath } from '../../app/routes.ts'
import { safeExternalUrl } from '../jobs/matchDisplay.ts'

function PolicyLink({ doc, label }: { readonly doc: PolicyDoc; readonly label: string }) {
  const text = `${label} (version ${doc.version})`
  const internal = doc.url === null ? null : toInternalPath(doc.url)
  if (internal !== null) {
    return (
      <Link to={internal} target="_blank" className="text-signal underline underline-offset-2">
        {text}
        <span className="sr-only"> (opens in a new tab)</span>
      </Link>
    )
  }
  const external = safeExternalUrl(doc.url)
  if (external !== null) {
    return (
      <a href={external} target="_blank" rel="noopener noreferrer" className="text-signal underline underline-offset-2">
        {text}
        <span className="sr-only"> (opens in a new tab)</span>
      </a>
    )
  }
  return (
    <span>
      {text} <span className="text-ink-muted">(document link not provided by the server)</span>
    </span>
  )
}

/** "I accept the Terms of Use and the Privacy Notice", with links to the exact versions. */
export function PolicyLinks({ policies }: { readonly policies: CurrentPolicies }) {
  return (
    <>
      I have read and accept the <PolicyLink doc={policies.terms} label="Terms of Use" /> and the{' '}
      <PolicyLink doc={policies.privacy} label="Privacy Notice" />.
    </>
  )
}
