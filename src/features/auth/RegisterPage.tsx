import { useCallback, useState, type FormEvent } from 'react'
import { getCurrentPolicies, register, type CurrentPolicies } from '../../api/auth.ts'
import { apiClient } from '../../api/client.ts'
import type { MetaFeatures } from '../../api/meta.ts'
import { Link } from '../../app/Link.tsx'
import { navigate } from '../../app/navigation.ts'
import { DataView } from '../../components/state/DataView.tsx'
import { Button } from '../../components/ui/Button.tsx'
import { CheckboxField, FormError, TextField } from '../../components/ui/Field.tsx'
import { NotYetAvailable } from '../../components/ui/NotYetAvailable.tsx'
import { PageHeader } from '../../components/ui/PageHeader.tsx'
import { useResource } from '../../lib/useResource.ts'
import { useSubmit } from '../../lib/useSubmit.ts'
import { useFeatures } from '../system/featuresContext.ts'
import { PolicyLinks } from './PolicyLinks.tsx'
import { policyLinksAvailable } from './policies.ts'
import { apiFieldErrors, hasErrors, normalizeEmail, passwordRules, validateRegistration, type FieldErrors } from './validation.ts'

const FIELD_MAP = { email: 'email', password: 'password', invite_code: 'inviteCode', terms_version: 'acceptPolicies', privacy_version: 'acceptPolicies' }

export function RegisterPage() {
  const features = useFeatures()
  const loadPolicies = useCallback((signal: AbortSignal) => getCurrentPolicies(apiClient, signal), [])
  const policies = useResource(loadPolicies)

  return (
    <>
      <PageHeader index="00" kicker="Access" title="Create account" />
      <div className="max-w-md">
        <DataView
          resource={features.state}
          rules={{ isEmpty: () => false }}
          subject="sign-up availability"
          onRetry={features.retry}
          empty={null}
        >
          {(f) =>
            f.registrationMode === 'closed' ? (
              <NotYetAvailable title="Registration is closed on this server.">
                <p>New accounts cannot be created right now. If you already have an account, sign in.</p>
              </NotYetAvailable>
            ) : (
              <DataView
                resource={policies.state}
                rules={{ isEmpty: (p) => !policyLinksAvailable(p) }}
                subject="the current Terms of Use and Privacy Notice"
                onRetry={policies.retry}
                empty={
                  <NotYetAvailable title="Registration needs the current policy documents.">
                    <p>The server did not provide links to the Terms of Use and Privacy Notice, so you cannot review and accept them yet.</p>
                  </NotYetAvailable>
                }
              >
                {(p) => <RegisterForm features={f} policies={p} />}
              </DataView>
            )
          }
        </DataView>
        <p className="mt-6 text-sm">
          Already have an account?{' '}
          <Link to="/sign-in" className="text-signal underline underline-offset-2">
            Sign in
          </Link>
        </p>
      </div>
    </>
  )
}

function RegisterForm({ features, policies }: { readonly features: MetaFeatures; readonly policies: CurrentPolicies }) {
  const submit = useSubmit()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [inviteCode, setInviteCode] = useState('')
  const [acceptPolicies, setAcceptPolicies] = useState(false)
  const [errors, setErrors] = useState<FieldErrors>({})
  const inviteOnly = features.registrationMode === 'invite_only'

  async function onSubmit(event: FormEvent) {
    event.preventDefault()
    const found = validateRegistration({ email, password, confirmPassword, inviteCode, acceptPolicies }, features.registrationMode)
    setErrors(found)
    if (hasErrors(found)) return
    const result = await submit.run(() =>
      register(apiClient, {
        email: normalizeEmail(email),
        password,
        termsVersion: policies.terms.version,
        privacyVersion: policies.privacy.version,
        inviteCode: inviteOnly ? inviteCode.trim() : null,
      }),
    )
    if (result.ok) {
      setPassword('')
      setConfirmPassword('')
      navigate('/check-email?kind=register')
    } else if (result.error.code === 'VALIDATION_ERROR') {
      setErrors(apiFieldErrors(result.error, FIELD_MAP))
    }
  }

  return (
    <form noValidate onSubmit={onSubmit} className="space-y-4">
      {inviteOnly && (
        <p className="text-sm text-ink-muted">This server is invite-only. You need an invite code sent to the email address you register with.</p>
      )}
      <TextField label="Email" type="email" autoComplete="email" value={email} onValue={setEmail} error={errors.email} required />
      <TextField
        label="Password"
        type="password"
        autoComplete="new-password"
        value={password}
        onValue={setPassword}
        error={errors.password}
        hint="Passwords on common breached-password lists are refused."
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
        label="Confirm password"
        type="password"
        autoComplete="new-password"
        value={confirmPassword}
        onValue={setConfirmPassword}
        error={errors.confirmPassword}
        required
      />
      {inviteOnly && (
        <TextField label="Invite code" autoComplete="off" value={inviteCode} onValue={setInviteCode} error={errors.inviteCode} required />
      )}
      <CheckboxField checked={acceptPolicies} onChecked={setAcceptPolicies} error={errors.acceptPolicies}>
        <PolicyLinks policies={policies} />
      </CheckboxField>
      <FormError error={submit.error} message={errors.form} />
      <Button type="submit" disabled={submit.pending}>
        {submit.pending ? 'Creating…' : 'Create account'}
      </Button>
    </form>
  )
}
