import { useState, type FormEvent } from 'react'
import { forgotPassword } from '../../api/auth.ts'
import { apiClient } from '../../api/client.ts'
import { Link } from '../../app/Link.tsx'
import { navigate } from '../../app/navigation.ts'
import { Button } from '../../components/ui/Button.tsx'
import { FormError, TextField } from '../../components/ui/Field.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'
import { useSubmit } from '../../lib/useSubmit.ts'
import { hasErrors, normalizeEmail, validateEmailOnly, type FieldErrors } from './validation.ts'

/** EP-AUTH-07: same answer for every address, so the page never reveals whether it exists. */
export function ForgotPasswordPage() {
  const submit = useSubmit()
  const [email, setEmail] = useState('')
  const [errors, setErrors] = useState<FieldErrors>({})

  async function onSubmit(event: FormEvent) {
    event.preventDefault()
    const found = validateEmailOnly(email)
    setErrors(found)
    if (hasErrors(found)) return
    const result = await submit.run(() => forgotPassword(apiClient, normalizeEmail(email)))
    if (result.ok) navigate('/check-email?kind=forgot')
  }

  return (
    <>
      <PageHeader index="00" kicker="Access" title="Forgot password" />
      <form noValidate onSubmit={onSubmit} className="max-w-md space-y-4">
        <p className="text-sm text-ink-muted">Enter the email you registered with. If it has an account, a reset link is sent to it.</p>
        <TextField label="Email" type="email" autoComplete="email" value={email} onValue={setEmail} error={errors.email} required />
        <FormError error={submit.error} />
        <Button type="submit" disabled={submit.pending}>
          {submit.pending ? 'Sending…' : 'Send reset link'}
        </Button>
        <p className="text-sm">
          <Link to="/sign-in" className="text-signal underline underline-offset-2">
            Back to sign in
          </Link>
        </p>
      </form>
    </>
  )
}
