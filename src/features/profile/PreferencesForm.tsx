import { useState, type FormEvent } from 'react'
import { apiClient } from '../../api/client.ts'
import {
  patchProfile,
  PROFILE_ARRANGEMENTS,
  RELOCATION,
  SALARY_PERIODS,
  SENIORITIES,
  SPONSORSHIP_NEEDED,
  type Profile,
} from '../../api/profile.ts'
import { Button } from '../../components/ui/Button.tsx'
import { FormError, FormNotice, SelectField, TextField } from '../../components/ui/Field.tsx'
import { useSubmit } from '../../lib/useSubmit.ts'
import { needsReauth } from '../auth/reauth.ts'
import { apiFieldErrors, type FieldErrors } from '../auth/validation.ts'
import {
  buildPreferencesBody,
  PREFERENCE_FIELD_MAP,
  preferencesToDraft,
  type OnReauthNeeded,
  type PreferencesDraft,
} from './profileForms.ts'

const ARRANGEMENT_LABELS: Record<(typeof PROFILE_ARRANGEMENTS)[number], string> = {
  worldwide_remote: 'Remote, worldwide',
  country_remote: 'Remote, limited to listed countries',
  hybrid: 'Hybrid',
  onsite: 'On-site',
}

const unset = { value: '', label: 'Not stated' }
const options = (values: readonly string[], labels: Readonly<Record<string, string>> = {}) => [
  unset,
  ...values.map((v) => ({ value: v, label: labels[v] ?? `${v[0]?.toUpperCase() ?? ''}${v.slice(1)}` })),
]

interface PreferencesFormProps {
  readonly profile: Profile
  readonly onSaved: (profile: Profile) => void
  readonly onReauthNeeded: OnReauthNeeded
}

/** EP-PROF-02. Every field is optional and clearable; "Not stated" sends null. */
export function PreferencesForm({ profile, onSaved, onReauthNeeded }: PreferencesFormProps) {
  const submit = useSubmit()
  const [draft, setDraft] = useState<PreferencesDraft>(() => preferencesToDraft(profile.preferences))
  const [errors, setErrors] = useState<FieldErrors>({})
  const [savedNotice, setSavedNotice] = useState(false)
  const set = (key: keyof PreferencesDraft) => (value: string) => {
    setSavedNotice(false)
    setDraft((d) => ({ ...d, [key]: value }))
  }

  async function save() {
    const built = buildPreferencesBody(draft)
    if (!built.ok) {
      setErrors(built.errors)
      return
    }
    setErrors({})
    const result = await submit.run(() => patchProfile(apiClient, built.body))
    if (result.ok) {
      setDraft(preferencesToDraft(result.value.preferences))
      setSavedNotice(true)
      onSaved(result.value)
    } else if (needsReauth(result.error)) {
      onReauthNeeded(() => void save())
    } else if (result.error.code === 'VALIDATION_ERROR') {
      setErrors(apiFieldErrors(result.error, PREFERENCE_FIELD_MAP))
    }
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    void save()
  }

  function toggleArrangement(value: string, on: boolean) {
    setSavedNotice(false)
    setDraft((d) => ({
      ...d,
      workArrangements: on ? [...new Set([...d.workArrangements, value])] : d.workArrangements.filter((a) => a !== value),
    }))
  }

  return (
    <form noValidate onSubmit={onSubmit} className="space-y-5">
      <div className="grid gap-4 sm:grid-cols-2">
        <TextField label="Display name" value={draft.displayName} onValue={set('displayName')} error={errors.displayName} autoComplete="name" />
        <TextField label="Headline" value={draft.headline} onValue={set('headline')} error={errors.headline} />
        <SelectField label="Seniority" value={draft.seniority} onValue={set('seniority')} options={options(SENIORITIES)} error={errors.seniority} />
        <TextField
          label="Roles you want"
          value={draft.rolePreferences}
          onValue={set('rolePreferences')}
          error={errors.rolePreferences}
          hint="Comma-separated, e.g. backend engineer, platform engineer"
        />
      </div>

      <fieldset>
        <legend className="text-sm font-semibold text-ink">Accepted work arrangements</legend>
        <p className="text-xs text-ink-muted">None selected means not stated: the arrangement component is then not scored.</p>
        <div className="mt-2 grid gap-2 sm:grid-cols-2">
          {PROFILE_ARRANGEMENTS.map((a) => (
            <label key={a} className="flex min-h-11 items-center gap-3 text-sm text-ink">
              <input
                type="checkbox"
                className="size-4 accent-signal"
                checked={draft.workArrangements.includes(a)}
                onChange={(e) => toggleArrangement(a, e.target.checked)}
              />
              {ARRANGEMENT_LABELS[a]}
            </label>
          ))}
        </div>
      </fieldset>

      <fieldset className="grid gap-4 sm:grid-cols-4">
        <legend className="mb-1 text-sm font-semibold text-ink sm:col-span-4">
          Salary expectation <span className="font-normal text-ink-muted">(compared only in the same currency and period; never converted)</span>
        </legend>
        <TextField label="Currency" value={draft.salaryCurrency} onValue={set('salaryCurrency')} error={errors.salaryCurrency} hint="e.g. USD" maxLength={3} />
        <TextField label="Minimum" inputMode="decimal" value={draft.salaryMin} onValue={set('salaryMin')} error={errors.salaryMin} />
        <TextField label="Maximum" inputMode="decimal" value={draft.salaryMax} onValue={set('salaryMax')} error={errors.salaryMax} />
        <SelectField label="Per" value={draft.salaryPeriod} onValue={set('salaryPeriod')} options={options(SALARY_PERIODS)} error={errors.salaryPeriod} />
      </fieldset>

      <div className="grid gap-4 sm:grid-cols-2">
        <TextField label="Current country" value={draft.currentCountry} onValue={set('currentCountry')} error={errors.currentCountry} hint="Two-letter code, e.g. KE" maxLength={2} />
        <TextField label="Target countries" value={draft.targetCountries} onValue={set('targetCountries')} error={errors.targetCountries} hint="Two-letter codes, comma-separated" />
        <SelectField
          label="Willing to relocate"
          value={draft.relocation}
          onValue={set('relocation')}
          options={options(RELOCATION, { conditional: 'Depends on the offer' })}
          error={errors.relocation}
        />
        <SelectField
          label="Need visa sponsorship"
          value={draft.sponsorshipNeeded}
          onValue={set('sponsorshipNeeded')}
          options={options(SPONSORSHIP_NEEDED, { unsure: 'Not sure' })}
          error={errors.sponsorshipNeeded}
          hint="Used for the eligibility check only, never for fit."
        />
        <TextField label="Languages" value={draft.languages} onValue={set('languages')} error={errors.languages} hint="Comma-separated" />
      </div>

      <FormError error={submit.error} />
      {savedNotice && <FormNotice>Preferences saved.</FormNotice>}
      <Button type="submit" disabled={submit.pending}>
        {submit.pending ? 'Saving…' : 'Save preferences'}
      </Button>
    </form>
  )
}
