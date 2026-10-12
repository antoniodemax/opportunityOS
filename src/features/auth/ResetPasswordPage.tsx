import { useState, type FormEvent } from 'react'
import { resetPassword } from '../../api/auth.ts'
import { apiClient } from '../../api/client.ts'
import { Link } from '../../app/Link.tsx'
import { LoadingState } from '../../components/state/LoadingState.tsx'
import { Button } from '../../components/ui/Button.tsx'
import { FormError, FormNotice, TextField } from '../../components/ui/Field.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'
import { useSubmit } from '../../lib/useSubmit.ts'
import { useSession } from './sessionContext.ts'
import { useFragmentToken } from './useFragmentToken.ts'
import { apiFieldErrors, hasErrors, passwordRules, validateNewPassword, type FieldErrors } from './validation.ts'

/** Landing page of `/reset-password#token=...` (EP-AUTH-08). Token: fragment -> memory -> body. */
export function ResetPasswordPage() {
  const fragment = useFragmentToken()
  const submit = useSubmit()
  const { refresh } = useSession()
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [errors, setErrors] = useState<FieldErrors>({})
  const [done, setDone] = useState(false)

  async function onSubmit(event: FormEvent) {
    event.preventDefault()
    if (fragment.status !== 'present') return
    const found = validateNewPassword(password, confirmPassword)
    setErrors(found)
    if (hasErrors(found)) return
    const result = await submit.run(() => resetPassword(apiClient, fragment.token, password))
    if (result.ok) {
      setPassword('')
      setConfirmPassword('')
      setDone(true)
      refresh() // all sessions were revoked server-side
    } else if (result.error.code === 'VALIDATION_ERROR') {
      setErrors(apiFieldErrors(result.error, { new_password: 'password' }))
    }
  }

  const invalidLink = submit.error !== null && submit.error.status === 400

  return (
    <>
      <PageHeader index="00" kicker="Access" title="Reset password" />
      <div className="max-w-md space-y-6">
        {fragment.status === 'reading' && <LoadingState label="your reset link" />}
        {fragment.status === 'missing' && (
          <p className="text-ink">
            This reset link is incomplete. Open the link from the email again, or{' '}
            <Link to="/forgot-password" className="text-signal underline underline-offset-2">
              request a new one
            </Link>
            .
          </p>
        )}
        {done && (
          <FormNotice>
            Your password was changed and every session was signed out.{' '}
            <Link to="/sign-in" className="text-signal underline underline-offset-2">
              Sign in with the new password
            </Link>
            .
          </FormNotice>
        )}
        {invalidLink && (
          <p className="text-ink">
            This reset link is invalid, has expired or was already used.{' '}
            <Link to="/forgot-password" className="text-signal underline underline-offset-2">
              Request a new one
            </Link>
            .
          </p>
        )}
        {fragment.status === 'present' && !done && !invalidLink && (
          <form noValidate onSubmit={onSubmit} className="space-y-4">
            <TextField
              label="New password"
              type="password"
              autoComplete="new-password"
              value={password}
              onValue={setPassword}
              error={errors.password}
              required
            />
            <ul aria-label="Password rules" className="space-y-0.5 text-xs">
              {passwordRules(password).map((rule) => (
                <li key={rule.id} className={rule.met ? 'text-ok' : 'text-ink-muted'}>
                  <span aria-hidden="true">{rule.met ? '✓ ' : '· '}</span>
                  {rule.label}
                  <span className="sr-only">{rule.met ? ' (met)' : ' (not met)'}</span>
                </li>
              ))}
            </ul>
            <TextField
              label="Confirm new password"
              type="password"
              autoComplete="new-password"
              value={confirmPassword}
              onValue={setConfirmPassword}
              error={errors.confirmPassword}
              required
            />
            <FormError error={submit.error} message={errors.form} />
            <Button type="submit" disabled={submit.pending}>
              {submit.pending ? 'Saving…' : 'Set new password'}
            </Button>
          </form>
        )}
      </div>
    </>
  )
}
