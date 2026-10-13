import { useEffect, useState, type FormEvent } from 'react'
import { apiClient } from '../../api/client.ts'
import { requestDeletion, type DeletionRequested } from '../../api/privacy.ts'
import { Button } from '../../components/ui/Button.tsx'
import { FormError, TextField } from '../../components/ui/Field.tsx'
import { Panel } from '../../components/ui/Panel.tsx'
import { useSubmit } from '../../lib/useSubmit.ts'
import {
  DELETE_CONFIRMATION,
  deletionConfirmed,
  deletionErrorKind,
  reauthCancelledMessage,
  type OnReauthNeeded,
} from './privacyLogic.ts'

interface DeletionPanelProps {
  readonly onReauthNeeded: OnReauthNeeded
  /** The server accepted the request: every session (this one too) is already revoked. */
  readonly onDeleted: (deletion: DeletionRequested) => void
  /** True while the other action runs or the password dialog is open. */
  readonly locked: boolean
  readonly onPendingChange: (pending: boolean) => void
}

/** EP-PRIV-04 account deletion (FR-PRIV-2): typed DELETE confirmation plus password re-entry. */
export function DeletionPanel({ onReauthNeeded, onDeleted, locked, onPendingChange }: DeletionPanelProps) {
  const submit = useSubmit()
  const [typed, setTyped] = useState('')
  const [cancelled, setCancelled] = useState<string | null>(null)
  const confirmed = deletionConfirmed(typed)

  useEffect(() => onPendingChange(submit.pending), [submit.pending, onPendingChange])

  async function send() {
    setCancelled(null)
    const result = await submit.run(() => requestDeletion(apiClient))
    if (result.ok) {
      onDeleted(result.value)
    } else if (deletionErrorKind(result.error) === 'reauth') {
      submit.clearError()
      onReauthNeeded(
        'Deleting your account needs your password again.',
        () => void send(),
        () => setCancelled(reauthCancelledMessage('delete')),
      )
    }
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    if (!confirmed || locked) return
    void send()
  }

  const alreadyRequested = submit.error !== null && deletionErrorKind(submit.error) === 'already_requested'

  return (
    <Panel id="delete" label="Delete" heading="Delete your account">
      <div className="space-y-4 text-sm">
        <ul className="max-w-prose list-outside list-[square] space-y-1.5 pl-5 text-ink-muted marker:text-danger">
          <li>
            <strong className="font-semibold text-ink">Immediately:</strong> every session is signed out, on every device,
            and you cannot sign in again.
          </li>
          <li>
            <strong className="font-semibold text-ink">After a grace period:</strong> the account and everything held for it
            are permanently deleted: profile facts, preferences, saved and dismissed jobs, your job reports, policy
            acceptances and computed match scores. The earliest deletion time is shown once you confirm.
          </li>
          <li>We email you a private link to check the status, because you will no longer be able to sign in.</li>
          <li>Copies inside backups expire on the backup retention schedule.</li>
          <li>
            <strong className="font-semibold text-ink">This cannot be undone or cancelled in the app.</strong> Download your
            data first if you want a copy.
          </li>
        </ul>
        <form noValidate onSubmit={onSubmit} className="max-w-sm space-y-4">
          <TextField
            label={`Type ${DELETE_CONFIRMATION} to confirm`}
            hint="Capital letters, exactly as shown."
            value={typed}
            onValue={setTyped}
            autoComplete="off"
            autoCapitalize="characters"
            autoCorrect="off"
            spellCheck={false}
          />
          {alreadyRequested ? (
            <FormError
              error={submit.error}
              message="A deletion request already exists for this account. Use the status link from the email to follow it."
            />
          ) : (
            <FormError error={submit.error} />
          )}
          {cancelled !== null && <FormError error={null} message={cancelled} />}
          <Button type="submit" disabled={!confirmed || submit.pending || locked}>
            {submit.pending ? 'Requesting…' : 'Delete my account'}
          </Button>
        </form>
      </div>
    </Panel>
  )
}
