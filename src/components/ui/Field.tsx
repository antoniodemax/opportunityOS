import { useId, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from 'react'
import type { ApiError } from '../../api/errors.ts'

const inputClass =
  'mt-1.5 block w-full min-h-11 rounded-[3px] border bg-surface px-3 py-2 text-[0.9375rem] text-ink placeholder:text-ink-faint focus:border-signal aria-[invalid=true]:border-danger'

interface FieldShellProps {
  readonly id: string
  readonly label: string
  readonly hint?: string | undefined
  readonly error?: string | undefined
  readonly children: ReactNode
}

function FieldShell({ id, label, hint, error, children }: FieldShellProps) {
  return (
    <div>
      <label htmlFor={id} className="block text-sm font-semibold text-ink">
        {label}
      </label>
      {children}
      {hint !== undefined && (
        <p id={`${id}-hint`} className="mt-1 text-xs text-ink-muted">
          {hint}
        </p>
      )}
      {error !== undefined && (
        <p id={`${id}-error`} className="mt-1 text-sm text-danger">
          {error}
        </p>
      )}
    </div>
  )
}

function describedBy(id: string, hint: string | undefined, error: string | undefined): string | undefined {
  const ids = [hint !== undefined ? `${id}-hint` : null, error !== undefined ? `${id}-error` : null].filter((v) => v !== null)
  return ids.length === 0 ? undefined : ids.join(' ')
}

interface TextFieldProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'className' | 'style' | 'id' | 'onChange' | 'value'> {
  readonly label: string
  readonly value: string
  readonly onValue: (value: string) => void
  readonly hint?: string | undefined
  readonly error?: string | undefined
}

export function TextField({ label, value, onValue, hint, error, ...rest }: TextFieldProps) {
  const id = useId()
  return (
    <FieldShell id={id} label={label} hint={hint} error={error}>
      <input
        id={id}
        value={value}
        onChange={(e) => onValue(e.target.value)}
        aria-invalid={error !== undefined}
        aria-describedby={describedBy(id, hint, error)}
        className={`${inputClass} border-line-strong`}
        {...rest}
      />
    </FieldShell>
  )
}

interface TextAreaFieldProps extends Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, 'className' | 'style' | 'id' | 'onChange' | 'value'> {
  readonly label: string
  readonly value: string
  readonly onValue: (value: string) => void
  readonly hint?: string | undefined
  readonly error?: string | undefined
}

export function TextAreaField({ label, value, onValue, hint, error, ...rest }: TextAreaFieldProps) {
  const id = useId()
  return (
    <FieldShell id={id} label={label} hint={hint} error={error}>
      <textarea
        id={id}
        value={value}
        onChange={(e) => onValue(e.target.value)}
        aria-invalid={error !== undefined}
        aria-describedby={describedBy(id, hint, error)}
        rows={4}
        className={`${inputClass} border-line-strong`}
        {...rest}
      />
    </FieldShell>
  )
}

interface SelectFieldProps extends Omit<SelectHTMLAttributes<HTMLSelectElement>, 'className' | 'style' | 'id' | 'onChange' | 'value'> {
  readonly label: string
  readonly value: string
  readonly onValue: (value: string) => void
  readonly options: ReadonlyArray<{ readonly value: string; readonly label: string }>
  readonly hint?: string | undefined
  readonly error?: string | undefined
}

export function SelectField({ label, value, onValue, options, hint, error, ...rest }: SelectFieldProps) {
  const id = useId()
  return (
    <FieldShell id={id} label={label} hint={hint} error={error}>
      <select
        id={id}
        value={value}
        onChange={(e) => onValue(e.target.value)}
        aria-invalid={error !== undefined}
        aria-describedby={describedBy(id, hint, error)}
        className={`${inputClass} border-line-strong`}
        {...rest}
      >
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    </FieldShell>
  )
}

interface CheckboxFieldProps {
  readonly checked: boolean
  readonly onChecked: (checked: boolean) => void
  readonly children: ReactNode
  readonly error?: string | undefined
}

export function CheckboxField({ checked, onChecked, children, error }: CheckboxFieldProps) {
  const id = useId()
  return (
    <div>
      <div className="flex items-start gap-3">
        <input
          id={id}
          type="checkbox"
          checked={checked}
          onChange={(e) => onChecked(e.target.checked)}
          aria-invalid={error !== undefined}
          aria-describedby={error === undefined ? undefined : `${id}-error`}
          className="mt-1 size-4 shrink-0 accent-signal"
        />
        <label htmlFor={id} className="text-sm text-ink">
          {children}
        </label>
      </div>
      {error !== undefined && (
        <p id={`${id}-error`} className="mt-1 text-sm text-danger">
          {error}
        </p>
      )}
    </div>
  )
}

interface FormErrorProps {
  readonly error: ApiError | null
  /** Client-side form-level message (e.g. registration closed). */
  readonly message?: string | undefined
}

/** Form-level failure: the server's safe message plus the request id (FR-UX-2, T14). */
export function FormError({ error, message }: FormErrorProps) {
  if (error === null && message === undefined) return null
  return (
    <div role="alert" className="rounded-panel border border-danger/50 bg-danger-wash px-4 py-3 text-sm">
      <p className="text-ink">{message ?? error?.message}</p>
      {error !== null && (
        <p className="mt-1 font-mono text-xs text-ink-muted">
          <span className="label mr-2">Request ID</span>
          {error.requestId === null ? 'not available' : <code className="select-all break-all text-ink">{error.requestId}</code>}
        </p>
      )}
    </div>
  )
}

/** Success / information note after a form action. */
export function FormNotice({ children }: { readonly children: ReactNode }) {
  return (
    <div role="status" className="rounded-panel border border-ok/50 bg-ok-wash px-4 py-3 text-sm text-ink">
      {children}
    </div>
  )
}
