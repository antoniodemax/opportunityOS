import { useState } from 'react'
import { apiClient } from '../../api/client.ts'
import { putJobState, type JobState } from '../../api/jobs.ts'
import { SafeText } from '../../components/content/SafeContent.tsx'
import { Button } from '../../components/ui/Button.tsx'
import { FormError } from '../../components/ui/Field.tsx'
import { useSubmit } from '../../lib/useSubmit.ts'

interface JobStateActionsProps {
  readonly jobId: string
  readonly jobTitle: string
  readonly state: JobState
  readonly onChange: (state: JobState) => void
}

/** Save / dismiss (EP-JOB-03) with an undo for the last change. Saved and dismissed are exclusive. */
export function JobStateActions({ jobId, jobTitle, state, onChange }: JobStateActionsProps) {
  const submit = useSubmit()
  const [undo, setUndo] = useState<{ readonly previous: JobState; readonly message: string } | null>(null)

  async function apply(next: JobState, message: string | null, previous: JobState) {
    const result = await submit.run(() => putJobState(apiClient, jobId, next))
    if (!result.ok) return
    onChange(next)
    setUndo(message === null ? null : { previous, message })
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Button
          variant="quiet"
          disabled={submit.pending}
          onClick={() => void apply({ saved: !state.saved, dismissed: false }, state.saved ? 'Removed from saved.' : 'Saved.', state)}
        >
          {state.saved ? 'Unsave' : 'Save'}
          <span className="sr-only">
            {' '}
            <SafeText text={jobTitle} max={120} />
          </span>
        </Button>
        <Button
          variant="quiet"
          disabled={submit.pending}
          onClick={() =>
            void apply({ saved: false, dismissed: !state.dismissed }, state.dismissed ? 'Restored.' : 'Dismissed.', state)
          }
        >
          {state.dismissed ? 'Restore' : 'Dismiss'}
          <span className="sr-only">
            {' '}
            <SafeText text={jobTitle} max={120} />
          </span>
        </Button>
        <p role="status" aria-live="polite" className="text-sm text-ink-muted">
          {undo !== null && (
            <>
              {undo.message}{' '}
              <button
                type="button"
                disabled={submit.pending}
                onClick={() => void apply(undo.previous, null, state)}
                className="min-h-11 font-mono text-xs uppercase tracking-[0.12em] text-ink underline underline-offset-4 hover:text-signal"
              >
                Undo
              </button>
            </>
          )}
        </p>
      </div>
      <FormError error={submit.error} />
    </div>
  )
}
