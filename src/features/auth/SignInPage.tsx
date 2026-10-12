import { useState, type FormEvent } from 'react'
import { login } from '../../api/auth.ts'
import { apiClient } from '../../api/client.ts'
import { Link } from '../../app/Link.tsx'
import { navigate, useSearch } from '../../app/navigation.ts'
import { FormError, TextField } from '../../components/ui/Field.tsx'
import { Button } from '../../components/ui/Button.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'
import { nextFromSearch } from '../../lib/nextPath.ts'
import { useSubmit } from '../../lib/useSubmit.ts'
import { useSession } from './sessionContext.ts'
import { hasErrors, normalizeEmail, validateLogin, type FieldErrors } from './validation.ts'

export function SignInPage() {
  const search = useSearch()
  // Review note: the return-to value is validated by toInternalPath (inside nextFromSearch)
  // before navigate() ever sees it; navigate() validates again.
  const next = nextFromSearch(search)
  const { state, signedIn } = useSession()
  const submit = useSubmit()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [errors, setErrors] = useState<FieldErrors>({})

  async function onSubmit(event: FormEvent) {
    event.preventDefault()
    const found = validateLogin(email, password)
    setErrors(found)
    if (hasErrors(found)) return
    const result = await submit.run(() => login(apiClient, normalizeEmail(email), password))
    if (result.ok) {
      setPassword('')
      signedIn(result.value)
      navigate(next)
    }
  }

  return (
    <>
      <PageHeader index="00" kicker="Access" title="Sign in" />
      <div className="max-w-md space-y-6">
        {state.status === 'signed_in' && (
          <p className="rounded-panel border border-line bg-surface px-4 py-3 text-sm text-ink">
            You are signed in as <strong className="font-semibold">{state.session.user.email}</strong>.{' '}
            <Link to={next} className="text-signal underline underline-offset-2">
              Continue
            </Link>
          </p>
        )}
        <form noValidate onSubmit={onSubmit} className="space-y-4" aria-describedby="signin-note">
          <TextField label="Email" type="email" autoComplete="email" value={email} onValue={setEmail} error={errors.email} required />
          <TextField
            label="Password"
            type="password"
            autoComplete="current-password"
            value={password}
            onValue={setPassword}
            error={errors.password}
            required
          />
          <FormError error={submit.error} />
          <Button type="submit" disabled={submit.pending}>
            {submit.pending ? 'Signing in…' : 'Sign in'}
          </Button>
        </form>
        <p id="signin-note" className="text-xs text-ink-muted">
          Your session is held in a secure cookie the app cannot read. Nothing is stored in this browser's storage.
        </p>
        <ul className="space-y-2 text-sm">
          <li>
            <Link to="/forgot-password" className="text-signal underline underline-offset-2">
              Forgot your password?
            </Link>
          </li>
          <li>
            <Link to="/register" className="text-signal underline underline-offset-2">
              Create an account
            </Link>
          </li>
        </ul>
      </div>
    </>
  )
}
