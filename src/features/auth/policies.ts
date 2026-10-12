import type { CurrentPolicies, PolicyDoc } from '../../api/auth.ts'
import { toInternalPath } from '../../app/routes.ts'
import { safeExternalUrl } from '../jobs/matchDisplay.ts'

/** Both documents have a link the user can open (an app path or an https URL). */
export function policyLinksAvailable(policies: CurrentPolicies): boolean {
  const ok = (doc: PolicyDoc) =>
    doc.url !== null && (toInternalPath(doc.url) !== null || safeExternalUrl(doc.url) !== null)
  return ok(policies.terms) && ok(policies.privacy)
}

/** Blank-line separated paragraphs of a policy document; each is rendered as plain text. */
export function policyParagraphs(text: string): string[] {
  return text
    .split(/\r?\n\s*\r?\n/)
    .map((p) => p.trim())
    .filter((p) => p.length > 0)
}
