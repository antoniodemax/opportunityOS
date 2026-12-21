import { capabilityNotices } from '../../api/meta.ts'
import { useFeatures } from './featuresContext.ts'

/**
 * Site-wide capability notices from GET /api/v1/meta/features (P1-T13 acceptance 4).
 * Shows only what the server itself reported. While loading it renders nothing (the
 * Briefing page carries the full loading/error states); on failure it says the server's
 * capabilities are unknown rather than assuming anything.
 */
export function CapabilityBanner() {
  const { state, retry } = useFeatures()

  if (state.status === 'loading') return null
  // The portfolio demo has no server, so server capability notices do not apply.
  if (typeof __DEMO__ !== 'undefined' && __DEMO__) return null

  if (state.status === 'error') {
    return (
      <div role="status" className="border-b border-danger/40 bg-danger-wash">
        <p className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2 text-sm text-ink sm:px-6">
          <span className="label text-danger">Server</span>
          <span>Server capabilities could not be checked, so availability of email and sign-up is unknown.</span>
          <button
            type="button"
            onClick={retry}
            className="font-mono text-xs text-ink underline underline-offset-4 hover:text-signal"
          >
            Check again
          </button>
          {state.error.requestId !== null && (
            <span className="font-mono text-xs text-ink-muted">Request ID {state.error.requestId}</span>
          )}
        </p>
      </div>
    )
  }

  const notices = capabilityNotices(state.data).filter((notice) => notice.tone === 'warning')
  if (notices.length === 0) return null
  return (
    <div role="status" className="border-b border-warn/40 bg-warn-wash">
      <ul className="mx-auto max-w-7xl px-4 py-2 sm:px-6">
        {notices.map((notice) => (
          <li key={notice.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 text-sm text-ink">
            <span className="label text-warn">Notice</span>
            <strong className="font-semibold">{notice.title}.</strong>
            <span className="text-ink-muted">{notice.body}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}
