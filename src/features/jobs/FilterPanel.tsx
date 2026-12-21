import { useState, type FormEvent } from 'react'
import { ARRANGEMENTS } from '../../api/jobs.ts'
import { SENIORITIES } from '../../api/profile.ts'
import { navigate } from '../../app/navigation.ts'
import { Button } from '../../components/ui/Button.tsx'
import { CheckboxField, SelectField, TextField } from '../../components/ui/Field.tsx'
import {
  COMPANY_MAX,
  DEFAULT_FILTERS,
  filtersToSearch,
  parseCountryList,
  POSTED_WITHIN,
  Q_MAX,
  type JobFilters,
  type Sort,
  type StateFilter,
} from './filters.ts'
import { arrangementLabel } from './matchDisplay.ts'

interface FilterPanelProps {
  readonly filters: JobFilters
  /** Source keys the server reports (EP-META-01 `sources`); null when it did not say. */
  readonly sources: readonly string[] | null
}

const STATE_LABELS: Record<StateFilter, string> = {
  hidden_dismissed: 'All except dismissed',
  all: 'All, including dismissed',
  saved: 'Saved only',
  dismissed: 'Dismissed only',
}

/** Filters live in the URL (P1-T24): applying navigates, so Back restores the previous view. */
export function FilterPanel({ filters, sources }: FilterPanelProps) {
  const [draft, setDraft] = useState<JobFilters>(filters)
  const [countries, setCountries] = useState(filters.country.join(', '))
  const [countryError, setCountryError] = useState<string | undefined>(undefined)
  const set = <K extends keyof JobFilters>(key: K, value: JobFilters[K]) => setDraft((d) => ({ ...d, [key]: value }))

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    const parsed = parseCountryList(countries)
    if (parsed.invalid.length > 0) {
      setCountryError(`Use two-letter country codes. Not recognised: ${parsed.invalid.slice(0, 5).join(', ')}`)
      return
    }
    setCountryError(undefined)
    navigate(`/opportunities${filtersToSearch({ ...draft, country: parsed.codes })}`)
  }

  function toggleArrangement(value: (typeof ARRANGEMENTS)[number], on: boolean) {
    set('workArrangement', on ? [...new Set([...draft.workArrangement, value])] : draft.workArrangement.filter((a) => a !== value))
  }

  return (
    <form noValidate onSubmit={onSubmit} aria-label="Job filters" className="space-y-4 rounded-panel border border-line bg-surface p-4">
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-1">
        <TextField label="Keywords" type="search" value={draft.q} onValue={(v) => set('q', v)} maxLength={Q_MAX} />
        <TextField label="Company" value={draft.company} onValue={(v) => set('company', v)} maxLength={COMPANY_MAX} />
        <TextField label="Countries" value={countries} onValue={setCountries} error={countryError} hint="Two-letter codes, e.g. KE, DE" />
        <SelectField
          label="Seniority"
          value={draft.seniority ?? ''}
          onValue={(v) => set('seniority', SENIORITIES.find((s) => s === v) ?? null)}
          options={[{ value: '', label: 'Any' }, ...SENIORITIES.map((s) => ({ value: s, label: s }))]}
        />
        <SelectField
          label="Salary"
          value={draft.hasSalary === null ? '' : String(draft.hasSalary)}
          onValue={(v) => set('hasSalary', v === '' ? null : v === 'true')}
          options={[
            { value: '', label: 'Any' },
            { value: 'true', label: 'Salary stated' },
            { value: 'false', label: 'Salary not stated' },
          ]}
        />
        <SelectField
          label="Posted within"
          value={draft.postedWithinDays === null ? '' : String(draft.postedWithinDays)}
          onValue={(v) => set('postedWithinDays', v === '' ? null : Number(v))}
          options={[{ value: '', label: 'Any time' }, ...POSTED_WITHIN.map((d) => ({ value: String(d), label: d === 1 ? '1 day' : `${d} days` }))]}
        />
        {sources !== null && sources.length > 0 && (
          <SelectField
            label="Source"
            value={draft.source[0] ?? ''}
            onValue={(v) => set('source', v === '' ? [] : [v])}
            options={[{ value: '', label: 'All sources' }, ...sources.map((s) => ({ value: s, label: s }))]}
          />
        )}
        <SelectField
          label="Show"
          value={draft.state}
          onValue={(v) => set('state', (Object.keys(STATE_LABELS) as StateFilter[]).find((s) => s === v) ?? DEFAULT_FILTERS.state)}
          options={(Object.keys(STATE_LABELS) as StateFilter[]).map((s) => ({ value: s, label: STATE_LABELS[s] }))}
        />
        <SelectField
          label="Sort by"
          value={draft.sort}
          onValue={(v) => set('sort', (v === 'fit_desc' ? 'fit_desc' : 'posted_desc') satisfies Sort)}
          options={[
            { value: 'posted_desc', label: 'Newest first' },
            { value: 'fit_desc', label: 'Highest fit first (top 500 matches)' },
          ]}
        />
      </div>
      <fieldset>
        <legend className="text-sm font-semibold text-ink">Work arrangement</legend>
        <div className="mt-2 grid gap-1 sm:grid-cols-2 lg:grid-cols-1">
          {ARRANGEMENTS.map((a) => (
            <label key={a} className="flex min-h-11 items-center gap-3 text-sm text-ink">
              <input
                type="checkbox"
                className="size-4 accent-signal"
                checked={draft.workArrangement.includes(a)}
                onChange={(e) => toggleArrangement(a, e.target.checked)}
              />
              {arrangementLabel(a, [])}
            </label>
          ))}
        </div>
      </fieldset>
      <CheckboxField checked={draft.includeClosed} onChecked={(v) => set('includeClosed', v)}>
        Include jobs that may be closed
      </CheckboxField>
      <div className="flex flex-wrap gap-3">
        <Button type="submit">Apply filters</Button>
        <Button variant="quiet" onClick={() => navigate('/opportunities')}>
          Clear all
        </Button>
      </div>
    </form>
  )
}
