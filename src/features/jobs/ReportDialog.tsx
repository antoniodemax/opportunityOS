import { useEffect, useRef, useState, type FormEvent } from 'react'
import { apiClient } from '../../api/client.ts'
import { REPORT_NOTE_MAX, REPORT_REASONS, reportJob, type ReportReason } from '../../api/jobs.ts'
import { Button } from '../../components/ui/Button.tsx'
import { FormError, FormNotice, TextAreaField } from '../../components/ui/Field.tsx'
import { useSubmit } from '../../lib/useSubmit.ts'

/** Report a listing (EP-JOB-04). Native <dialog>: focus moves in, Escape closes. */
export function ReportDialog({ jobId }: { readonly jobId: string }) {
  const ref = useRef<HTMLDialogElement>(null)
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState<ReportReason | ''>('')
  const [note, setNote] = useState('')
  const [reasonError, setReasonError] = useState<string | undefined>(undefined)
  const [sent, setSent] = useState(false)
  const submit = useSubmit()

  useEffect(() => {
    const dialog = ref.current
    if (dialog === null) return
    if (open && !dialog.open) dialog.showModal()
    if (!open && dialog.open) dialog.close()
  }, [open])

  async function onSubmit(event: FormEvent) {
    event.preventDefault()
    if (reason === '') {
      setReasonError('Choose a reason.')
      return
    }
    setReasonError(undefined)
    const result = await submit.run(() => reportJob(apiClient, jobId, reason, note.slice(0, REPORT_NOTE_MAX)))
    if (result.ok) setSent(true)
  }

  const duplicate = submit.error?.status === 409

  return (
    <>
      <Button variant="quiet" onClick={() => setOpen(true)} disabled={sent}>
        {sent ? 'Reported' : 'Report this listing'}
      </Button>
      <dialog
        ref={ref}
        onClose={() => setOpen(false)}
        aria-labelledby="report-title"
        className="m-auto w-[min(32rem,calc(100vw-2rem))] rounded-panel border border-line-strong bg-surface p-6 text-ink backdrop:bg-ink/40"
      >
        {sent ? (
          <div className="space-y-4">
            <h2 id="report-title" className="font-display text-xl font-semibold">
              Report sent
            </h2>
            <FormNotice>Thank you. An administrator will review this listing.</FormNotice>
            <Button variant="quiet" onClick={() => setOpen(false)}>
              Close
            </Button>
          </div>
        ) : (
          <form noValidate onSubmit={onSubmit} className="space-y-4">
            <h2 id="report-title" className="font-display text-xl font-semibold">
              Report this listing
            </h2>
            <fieldset aria-describedby={reasonError === undefined ? undefined : 'report-reason-error'}>
              <legend className="text-sm font-semibold">Reason</legend>
              <div className="mt-2 space-y-1">
                {REPORT_REASONS.map((r) => (
                  <label key={r.value} className="flex min-h-11 items-center gap-3 text-sm">
                    <input
                      type="radio"
                      name="report-reason"
                      value={r.value}
                      checked={reason === r.value}
                      onChange={() => setReason(r.value)}
                      className="size-4 accent-signal"
                    />
                    {r.label}
                  </label>
                ))}
              </div>
              {reasonError !== undefined && (
                <p id="report-reason-error" className="mt-1 text-sm text-danger">
                  {reasonError}
                </p>
              )}
            </fieldset>
            <TextAreaField label="Details (optional)" value={note} onValue={setNote} maxLength={REPORT_NOTE_MAX} hint={`Up to ${REPORT_NOTE_MAX} characters. Do not include personal data.`} />
            {duplicate ? (
              <FormError error={submit.error} message="You already have an open report for this listing." />
            ) : (
              <FormError error={submit.error} />
            )}
            <div className="flex flex-wrap gap-3">
              <Button type="submit" disabled={submit.pending}>
                {submit.pending ? 'Sending…' : 'Send report'}
              </Button>
              <Button variant="quiet" onClick={() => setOpen(false)}>
                Cancel
              </Button>
            </div>
          </form>
        )}
      </dialog>
    </>
  )
}
