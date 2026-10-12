import type { CurrentPolicies, PolicyDoc } from '../../api/auth.ts'
import { toInternalPath } from '../../app/routes.ts'
import { safeExternalUrl } from '../jobs/matchDisplay.ts'

/** Both documents have a link the user can open (an app path or an https URL). */
export function policyLinksAvailable(policies: CurrentPolicies): boolean {
  const ok = (doc: PolicyDoc) =>
    doc.url !== null && (toInternalPath(doc.url) !== null || safeExternalUrl(doc.url) !== null)
  return ok(policies.terms) && ok(policies.privacy)
}
