import { useEffect, useState } from 'react'
import { apiClient } from '../../api/client.ts'
import { exportMyData } from '../../api/privacy.ts'
import { Button } from '../../components/ui/Button.tsx'
import { FormError, FormNotice } from '../../components/ui/Field.tsx'
import { Panel } from '../../components/ui/Panel.tsx'
import { downloadJson } from '../../lib/download.ts'
import { useSubmit } from '../../lib/useSubmit.ts'
import { exportErrorKind, exportFileName, formatDateTime, reauthCancelledMessage, type OnReauthNeeded } from './privacyLogic.ts'

/**
 * EP-PRIV-03 export (FR-PRIV-1). Needs a fresh password re-entry (401 REAUTH_REQUIRED opens
 * the dialog, then the download is retried). The JSON is saved through a Blob and a revoked
 * object URL; nothing is kept in web storage.
 */
interface ExportPanelProps {
  readonly onReauthNeeded: OnReauthNeeded
  /** True while the other action runs or the password dialog is open. */
  readonly locked: boolean
  readonly onPendingChange: (pending: boolean) => void
}

export function ExportPanel({ onReauthNeeded, locked, onPendingChange }: ExportPanelProps) {
  const submit = useSubmit()
  const [done, setDone] = useState<{ readonly fileName: string; readonly exportedAt: string } | null>(null)
  const [localError, setLocalError] = useState<string | null>(null)

  useEffect(() => onPendingChange(submit.pending), [submit.pending, onPendingChange])

  async function download() {
    setDone(null)
    setLocalError(null)
    const result = await submit.run(() => exportMyData(apiClient))
    if (result.ok) {
      const fileName = exportFileName(result.value.exportedAt)
      try {
        downloadJson(fileName, result.value.document)
        setDone({ fileName, exportedAt: result.value.exportedAt })
      } catch {
        setLocalError('The export arrived but this browser could not save the file. Try again, or try another browser.')
      }
    } else if (exportErrorKind(result.error) === 'reauth') {
      submit.clearError()
      onReauthNeeded(
        'Downloading your data needs your password again.',
        () => void download(),
        () => setLocalError(reauthCancelledMessage('export')),
      )
    }
  }

  const rateLimited = submit.error !== null && exportErrorKind(submit.error) === 'rate_limited'

  return (
    <Panel id="export" label="Export" heading="Download your data">
      <div className="space-y-4 text-sm">
        <p className="max-w-prose text-ink-muted">
          One JSON file with your account details, profile facts, preferences, saved and dismissed jobs, the jobs you
          reported and your policy acceptances. Computed match scores and security records are not included.
        </p>
        <div className="flex gap-3 rounded-panel border border-warn/50 bg-warn-wash px-4 py-3">
          <span aria-hidden="true" className="mt-1.5 size-2 shrink-0 rounded-full bg-warn" />
          <p className="text-ink">
            <span className="label mr-2 text-warn">Warning</span>
            The file is <strong className="font-semibold">not encrypted</strong>. Anyone who gets it can read your
            personal data, so store it somewhere private.
          </p>
        </div>
        <p className="text-ink-muted">You may be asked to confirm your password. Exports are limited per day.</p>
        {rateLimited ? (
          <FormError
            error={submit.error}
            message="The daily export limit for your account was reached. Try again later; the limit resets within 24 hours."
          />
        ) : (
          <FormError error={submit.error} />
        )}
        {localError !== null && <FormError error={null} message={localError} />}
        {done !== null && (
          <FormNotice>
            Saved as <code className="font-mono text-xs break-all">{done.fileName}</code> (exported{' '}
            <time dateTime={done.exportedAt}>{formatDateTime(done.exportedAt)}</time>). Check your downloads folder.
          </FormNotice>
        )}
        <Button onClick={() => void download()} disabled={submit.pending || locked}>
          {submit.pending ? 'Preparing…' : 'Download my data'}
        </Button>
      </div>
    </Panel>
  )
}
