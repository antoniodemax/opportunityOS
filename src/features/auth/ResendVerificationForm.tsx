import { useState, type FormEvent } from 'react'
import { resendVerification } from '../../api/auth.ts'
import { apiClient } from '../../api/client.ts'
import { Button } from '../../components/ui/Button.tsx'
import { FormError, FormNotice, TextField } from '../../components/ui/Field.tsx'
import { useSubmit } from '../../lib/useSubmit.ts'
import { useFeatures } from '../system/featuresContext.ts'
import { checkEmailCopy, hasErrors, normalizeEmail, validateEmailOnly, type FieldErrors } from './validation.ts'

/** EP-AUTH-03. The answer is the same whether or not the address has an account. */
export function ResendVerificationForm({ initialEmail = '' }: { readonly initialEmail?: string }) {
  const { state } = useFeatures()
  const emailConfigured = state.status === 'success' ? state.data.email : null
  const submit = useSubmit()
  const [email, setEmail] = useState(initialEmail)
  const [errors, setErrors] = useState<FieldErrors>({})
  const [sent, setSent] = useState(false)

  async function onSubmit(event: FormEvent) {
    event.preventDefault()
    const found = validateEmailOnly(email)
    setErrors(found)
    if (hasErrors(found)) return
    const result = await submit.run(() => resendVerification(apiClient, normalizeEmail(email)))
    setSent(result.ok)
  }

  return (
    <form noValidate onSubmit={onSubmit} className="space-y-3">
      <TextField label="Email" type="email" autoComplete="email" value={email} onValue={setEmail} error={errors.email} />
      <FormError error={submit.error} />
      {sent && <FormNotice>{checkEmailCopy('resend', emailConfigured)}</FormNotice>}
      <Button type="submit" variant="quiet" disabled={submit.pending}>
        {submit.pending ? 'Sending…' : 'Send a new verification link'}
      </Button>
    </form>
  )
}
