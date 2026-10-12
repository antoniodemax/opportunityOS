import { useCallback, useId, useState, type FormEvent } from 'react'
import { apiClient } from '../../api/client.ts'
import {
  COLLECTION_SPECS,
  createFact,
  deleteFact,
  listFacts,
  updateFact,
  type Collection,
  type Fact,
  type FieldSpec,
} from '../../api/profile.ts'
import { DataView } from '../../components/state/DataView.tsx'
import { EmptyState } from '../../components/state/EmptyState.tsx'
import { Button } from '../../components/ui/Button.tsx'
import { FormError, TextAreaField, TextField } from '../../components/ui/Field.tsx'
import { safeHref, UNTRUSTED_LINK_REL, UNTRUSTED_LINK_TARGET } from '../../lib/safeContent.ts'
import { useResource } from '../../lib/useResource.ts'
import { useSubmit } from '../../lib/useSubmit.ts'
import type { ResourceState } from '../../lib/viewState.ts'
import { needsReauth } from '../auth/reauth.ts'
import { apiFieldErrors, type FieldErrors } from '../auth/validation.ts'
import { buildFactBody, emptyDraft, factToDraft, SOURCE_LABELS, type Draft, type OnReauthNeeded } from './profileForms.ts'

interface FactCollectionProps {
  readonly collection: Collection
  readonly onReauthNeeded: OnReauthNeeded
}

/** One of the six fact collections (EP-PROF-03..06): list, add, edit, delete. */
export function FactCollection({ collection, onReauthNeeded }: FactCollectionProps) {
  const spec = COLLECTION_SPECS[collection]
  const load = useCallback((signal: AbortSignal) => listFacts(apiClient, collection, signal), [collection])
  const resource = useResource(load)
  // Successful writes update this local copy from the server's answers (no refetch).
  const [local, setLocal] = useState<{ readonly items: readonly Fact[]; readonly at: number } | null>(null)
  const [adding, setAdding] = useState(false)
  const headingId = useId()

  const state: ResourceState<readonly Fact[]> =
    local === null ? resource.state : { status: 'success', data: local.items, receivedAt: local.at }
  const current = state.status === 'success' ? state.data : null
  const replace = (items: readonly Fact[]) => setLocal({ items, at: Date.now() })

  return (
    <section aria-labelledby={headingId} className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line pb-2">
        <h2 id={headingId} className="font-display text-xl font-semibold text-ink">
          {spec.title}
        </h2>
        {current !== null && !adding && (
          <Button variant="quiet" onClick={() => setAdding(true)}>
            Add {spec.singular}
          </Button>
        )}
      </div>
      {adding && current !== null && (
        <FactForm
          collection={collection}
          initial={emptyDraft(collection)}
          submitLabel={`Add ${spec.singular}`}
          onReauthNeeded={onReauthNeeded}
          save={(body) => createFact(apiClient, collection, body)}
          onDone={(fact) => {
            setAdding(false)
            if (fact !== null) replace([...current, fact])
          }}
        />
      )}
      <DataView
        resource={state}
        rules={{ isEmpty: (items) => items.length === 0 }}
        subject={`your ${spec.title.toLowerCase()}`}
        onRetry={() => {
          setLocal(null)
          resource.retry()
        }}
        empty={
          adding ? null : (
            <EmptyState title={`No ${spec.title.toLowerCase()} entered yet.`}>
              Matching treats this as missing data ("not scored"), never as a zero.
            </EmptyState>
          )
        }
      >
        {(items) => (
          <ul className="divide-y divide-line rounded-panel border border-line bg-surface">
            {items.map((fact) => (
              <FactRow
                key={fact.id}
                collection={collection}
                fact={fact}
                onReauthNeeded={onReauthNeeded}
                onChanged={(next) => replace(next === null ? items.filter((f) => f.id !== fact.id) : items.map((f) => (f.id === fact.id ? next : f)))}
              />
            ))}
          </ul>
        )}
      </DataView>
    </section>
  )
}

function FactValueView({ field, value }: { readonly field: FieldSpec; readonly value: Fact['values'][string] }) {
  if (value === null || value === undefined || value === '' || (Array.isArray(value) && value.length === 0)) return null
  if (field.kind === 'url' && typeof value === 'string') {
    const href = safeHref(value)
    return href === null ? (
      <span>{value}</span>
    ) : (
      <a href={href} rel={UNTRUSTED_LINK_REL} target={UNTRUSTED_LINK_TARGET} referrerPolicy="no-referrer" className="break-all text-signal underline underline-offset-2">
        {value}
        <span className="sr-only"> (opens in a new tab)</span>
      </a>
    )
  }
  return <span className="whitespace-pre-line break-words">{Array.isArray(value) ? value.join(', ') : String(value)}</span>
}

interface FactRowProps {
  readonly collection: Collection
  readonly fact: Fact
  readonly onReauthNeeded: OnReauthNeeded
  /** Updated fact, or null when deleted. */
  readonly onChanged: (fact: Fact | null) => void
}

function FactRow({ collection, fact, onReauthNeeded, onChanged }: FactRowProps) {
  const spec = COLLECTION_SPECS[collection]
  const [editing, setEditing] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const remove = useSubmit()
  const primary = fact.values[spec.primary]

  async function doDelete() {
    const result = await remove.run(() => deleteFact(apiClient, collection, fact.id))
    if (result.ok) onChanged(null)
    else if (needsReauth(result.error)) onReauthNeeded(() => void doDelete())
  }

  if (editing) {
    return (
      <li className="p-4">
        <FactForm
          collection={collection}
          initial={factToDraft(collection, fact)}
          submitLabel="Save changes"
          onReauthNeeded={onReauthNeeded}
          save={(body) => updateFact(apiClient, collection, fact.id, body)}
          onDone={(updated) => {
            setEditing(false)
            if (updated !== null) onChanged(updated)
          }}
        />
      </li>
    )
  }

  return (
    <li className="flex flex-col gap-3 p-4 sm:flex-row sm:items-start sm:justify-between">
      <div className="min-w-0 space-y-1 text-sm">
        <p className="font-semibold text-ink">{typeof primary === 'string' ? primary : `Unnamed ${spec.singular}`}</p>
        <dl className="grid gap-x-3 gap-y-0.5 text-ink-muted sm:grid-cols-[auto_1fr]">
          {spec.fields
            .filter((f) => f.key !== spec.primary && fact.values[f.key] !== null && fact.values[f.key] !== '')
            .map((f) => (
              <div key={f.key} className="contents">
                <dt className="label self-center">{f.label}</dt>
                <dd className="min-w-0 text-ink">
                  <FactValueView field={f} value={fact.values[f.key] ?? null} />
                </dd>
              </div>
            ))}
        </dl>
        <p className={`label ${fact.source === 'resume_extracted' ? 'text-warn' : ''}`}>{SOURCE_LABELS[fact.source]}</p>
      </div>
      <div className="flex shrink-0 flex-wrap items-center gap-2">
        {confirmDelete ? (
          <>
            <Button variant="quiet" onClick={() => void doDelete()} disabled={remove.pending}>
              {remove.pending ? 'Deleting…' : 'Confirm delete'}
            </Button>
            <Button variant="quiet" onClick={() => setConfirmDelete(false)}>
              Keep
            </Button>
          </>
        ) : (
          <>
            <Button variant="quiet" onClick={() => setEditing(true)}>
              Edit<span className="sr-only"> {typeof primary === 'string' ? primary : spec.singular}</span>
            </Button>
            <Button variant="quiet" onClick={() => setConfirmDelete(true)}>
              Delete<span className="sr-only"> {typeof primary === 'string' ? primary : spec.singular}</span>
            </Button>
          </>
        )}
      </div>
      {remove.error !== null && (
        <div className="sm:basis-full">
          <FormError error={remove.error} />
        </div>
      )}
    </li>
  )
}

interface FactFormProps {
  readonly collection: Collection
  readonly initial: Draft
  readonly submitLabel: string
  readonly onReauthNeeded: OnReauthNeeded
  readonly save: (body: Record<string, unknown>) => Promise<Fact>
  /** Saved fact, or null when cancelled. */
  readonly onDone: (fact: Fact | null) => void
}

function FactForm({ collection, initial, submitLabel, onReauthNeeded, save, onDone }: FactFormProps) {
  const spec = COLLECTION_SPECS[collection]
  const submit = useSubmit()
  const [draft, setDraft] = useState<Draft>(initial)
  const [errors, setErrors] = useState<FieldErrors>({})

  async function persist() {
    const built = buildFactBody(collection, draft)
    if (!built.ok) {
      setErrors(built.errors)
      return
    }
    setErrors({})
    const result = await submit.run(() => save(built.body))
    if (result.ok) onDone(result.value)
    else if (needsReauth(result.error)) onReauthNeeded(() => void persist())
    else if (result.error.code === 'VALIDATION_ERROR') {
      setErrors(apiFieldErrors(result.error, Object.fromEntries(spec.fields.map((f) => [f.key, f.key]))))
    }
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    void persist()
  }

  return (
    <form noValidate onSubmit={onSubmit} className="space-y-4 rounded-panel border border-line-strong bg-surface p-4">
      <div className="grid gap-4 sm:grid-cols-2">
        {spec.fields.map((field) => {
          const common = {
            label: field.required ? field.label : `${field.label} (optional)`,
            value: draft[field.key] ?? '',
            onValue: (value: string) => setDraft((d) => ({ ...d, [field.key]: value })),
            error: errors[field.key],
            hint: field.hint,
          }
          return field.kind === 'longtext' ? (
            <div key={field.key} className="sm:col-span-2">
              <TextAreaField {...common} maxLength={field.max} />
            </div>
          ) : (
            <TextField
              key={field.key}
              {...common}
              type={field.kind === 'date' ? 'date' : field.kind === 'url' ? 'url' : 'text'}
              inputMode={field.kind === 'number' ? 'decimal' : undefined}
              maxLength={field.max}
            />
          )
        })}
      </div>
      <FormError error={submit.error} message={errors.form} />
      <div className="flex flex-wrap gap-3">
        <Button type="submit" disabled={submit.pending}>
          {submit.pending ? 'Saving…' : submitLabel}
        </Button>
        <Button variant="quiet" onClick={() => onDone(null)}>
          Cancel
        </Button>
      </div>
    </form>
  )
}
