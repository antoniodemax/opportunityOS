import { useEffect, useRef, useState, type FormEvent } from 'react'
import { reauth } from '../../api/auth.ts'
import { apiClient } from '../../api/client.ts'
import { Button } from '../../components/ui/Button.tsx'
import { FormError, TextField } from '../../components/ui/Field.tsx'
import { useSubmit } from '../../lib/useSubmit.ts'

interface ReauthDialogProps {
  readonly open: boolean
  /** Called after the server accepted the password (reauth_at set, valid ~5 minutes). */
  readonly onConfirmed: () => void
  readonly onCancel: () => void
  readonly reason?: string
}

/**
 * Password re-entry (EP-AUTH-09) for actions the server marks "reauth" (401 REAUTH_REQUIRED).
 * Native <dialog> + showModal(): focus is moved into the dialog and Escape cancels.
 * The password is held in component state only and cleared on close.
 */
export function ReauthDialog({ open, onConfirmed, onCancel, reason }: ReauthDialogProps) {
  const ref = useRef<HTMLDialogElement>(null)
  const submit = useSubmit()
  const [password, setPassword] = useState('')

  useEffect(() => {
    const dialog = ref.current
    if (dialog === null) return
    if (open && !dialog.open) dialog.showModal()
    if (!open && dialog.open) dialog.close()
  }, [open])

  function close() {
    setPassword('')
    submit.clearError()
    onCancel()
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault()
    if (password === '') return
    const result = await submit.run(() => reauth(apiClient, password))
    setPassword('')
    if (result.ok) onConfirmed()
  }

  return (
    <dialog
      ref={ref}
      onCancel={(e) => {
        e.preventDefault()
        close()
      }}
      aria-labelledby="reauth-title"
      className="m-auto w-[min(28rem,calc(100vw-2rem))] rounded-panel border border-line-strong bg-surface p-6 text-ink backdrop:bg-ink/40"
    >
      <form noValidate onSubmit={onSubmit} className="space-y-4">
        <h2 id="reauth-title" className="font-display text-xl font-semibold">
          Confirm your password
        </h2>
        <p className="text-sm text-ink-muted">{reason ?? 'This action needs your password again for safety.'}</p>
        <TextField label="Password" type="password" autoComplete="current-password" value={password} onValue={setPassword} />
        <FormError error={submit.error} />
        <div className="flex flex-wrap gap-3">
          <Button type="submit" disabled={submit.pending || password === ''}>
            {submit.pending ? 'Checking…' : 'Confirm'}
          </Button>
          <Button variant="quiet" onClick={close}>
            Cancel
          </Button>
        </div>
      </form>
    </dialog>
  )
}
