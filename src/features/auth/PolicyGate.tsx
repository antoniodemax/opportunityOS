import { useCallback, useState, type FormEvent } from 'react'
import { acceptPolicies, getCurrentPolicies, type CurrentPolicies } from '../../api/auth.ts'
import { apiClient } from '../../api/client.ts'
import { DataView } from '../../components/state/DataView.tsx'
import { Button } from '../../components/ui/Button.tsx'
import { CheckboxField, FormError } from '../../components/ui/Field.tsx'
import { NotYetAvailable } from '../../components/ui/NotYetAvailable.tsx'
import { Panel } from '../../components/ui/Panel.tsx'
import { useResource } from '../../lib/useResource.ts'
import { useSubmit } from '../../lib/useSubmit.ts'
import { PolicyLinks } from './PolicyLinks.tsx'
import { policyLinksAvailable } from './policies.ts'

/** Policy re-acceptance screen (FR-PRIV-3.2): shown when the session says acceptance is required. */
export function PolicyGate({ onAccepted }: { readonly onAccepted: () => void }) {
  const load = useCallback((signal: AbortSignal) => getCurrentPolicies(apiClient, signal), [])
  const policies = useResource(load)
  return (
    <Panel label="Updated terms" heading="Review the updated policies">
      <DataView
        resource={policies.state}
        rules={{ isEmpty: (p) => !policyLinksAvailable(p) }}
        subject="the current policies"
        onRetry={policies.retry}
        empty={
          <NotYetAvailable title="The policy documents are not available.">
            <p>The server did not provide links to the current documents, so they cannot be reviewed and accepted yet.</p>
          </NotYetAvailable>
        }
      >
        {(p) => <AcceptForm policies={p} onAccepted={onAccepted} />}
      </DataView>
    </Panel>
  )
}

function AcceptForm({ policies, onAccepted }: { readonly policies: CurrentPolicies; readonly onAccepted: () => void }) {
  const submit = useSubmit()
  const [checked, setChecked] = useState(false)
  const [error, setError] = useState<string | undefined>(undefined)

  async function onSubmit(event: FormEvent) {
    event.preventDefault()
    if (!checked) {
      setError('Accept both documents to continue.')
      return
    }
    setError(undefined)
    const result = await submit.run(() => acceptPolicies(apiClient, policies.terms.version, policies.privacy.version))
    if (result.ok) onAccepted()
  }

  return (
    <form noValidate onSubmit={onSubmit} className="max-w-md space-y-4 text-sm">
      <p className="text-ink-muted">The Terms of Use or Privacy Notice changed since you last accepted them. Your data is unchanged.</p>
      <CheckboxField checked={checked} onChecked={setChecked} error={error}>
        <PolicyLinks policies={policies} />
      </CheckboxField>
      <FormError error={submit.error} />
      <Button type="submit" disabled={submit.pending}>
        {submit.pending ? 'Saving…' : 'Accept and continue'}
      </Button>
    </form>
  )
}
