import { useState, type ReactNode } from 'react'
import { toApiError, type ApiError } from '../api/errors.ts'
import { useSession } from '../features/auth/sessionContext.ts'
import { CapabilityBanner } from '../features/system/CapabilityBanner.tsx'
import { useFeatures } from '../features/system/featuresContext.ts'
import { Link } from './Link.tsx'
import { ROUTES, type RouteDef } from './routes.ts'

interface AppShellProps {
  readonly route: RouteDef
  readonly children: ReactNode
}

function BrandMark() {
  // Reticle: the "command center" glyph. Decorative; the wordmark carries the name.
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" className="size-6 shrink-0 text-signal" fill="none">
      <circle cx="12" cy="12" r="8.25" stroke="currentColor" strokeWidth="1.5" />
      <circle cx="12" cy="12" r="2.25" fill="currentColor" />
      <path d="M12 1.5v5M12 17.5v5M1.5 12h5M17.5 12h5" stroke="currentColor" strokeWidth="1.5" />
    </svg>
  )
}

function ServerReadout() {
  const { state } = useFeatures()
  let dot = 'bg-ink-faint animate-pulse-dot'
  let text = 'Checking server'
  if (state.status === 'success') {
    dot = 'bg-ok'
    text = 'Server reachable'
  } else if (state.status === 'error') {
    dot = 'bg-danger'
    text = 'Server unreachable'
  }
  return (
    <p className="label hidden items-center gap-2 sm:flex" aria-live="polite">
      <span aria-hidden="true" className={`size-1.5 rounded-full ${dot}`} />
      {text}
    </p>
  )
}

function PrimaryNav({ current }: { readonly current: RouteDef }) {
  const { state } = useFeatures()
  // UX hint only: the server returns 404 for admin routes when they are disabled.
  const showAdmin = state.status === 'success' && state.data.adminApi
  const items = ROUTES.filter((route) => route.nav !== null && (route.id !== 'admin' || showAdmin))
  // The job detail page lives under Opportunities in the navigation.
  const currentNavId = current.id === 'job-detail' ? 'opportunities' : current.id

  return (
    <nav aria-label="Primary" className="lg:sticky lg:top-6">
      <p className="label mb-3 hidden lg:block">Sections</p>
      <ul className="-mx-4 flex gap-1 overflow-x-auto px-4 pb-1 lg:mx-0 lg:flex-col lg:gap-0.5 lg:overflow-visible lg:px-0">
        {items.map((route) => {
          const active = route.id === currentNavId
          return (
            <li key={route.id} className="shrink-0">
              <Link
                to={route.path}
                aria-current={active ? 'page' : undefined}
                className={`group flex min-h-11 items-center gap-3 rounded-[3px] border px-3 text-sm transition-colors lg:border-transparent lg:border-l-2 lg:rounded-none ${
                  active
                    ? 'border-line-strong bg-surface text-ink lg:border-l-signal lg:bg-transparent'
                    : 'border-line text-ink-muted hover:text-ink lg:hover:border-l-line-strong'
                }`}
              >
                <span className={`font-mono text-[0.6875rem] tracking-widest ${active ? 'text-signal' : 'text-ink-faint'}`}>
                  {route.nav?.index}
                </span>
                <span className={active ? 'font-semibold' : ''}>{route.nav?.label}</span>
              </Link>
            </li>
          )
        })}
      </ul>
    </nav>
  )
}

/** Sign-in state in the header. The server's session is the truth; this is a reflection of it. */
function AccountControl() {
  const { state, signOut } = useSession()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)
  const linkClass =
    'inline-flex min-h-11 items-center font-mono text-xs uppercase tracking-[0.12em] text-ink underline-offset-4 hover:text-signal hover:underline'

  if (state.status === 'checking') return null
  if (state.status === 'unknown') return <span className="label">Session unknown</span>
  if (state.status === 'anonymous') {
    return (
      <Link to="/sign-in" className={linkClass}>
        Sign in
      </Link>
    )
  }

  async function onSignOut() {
    setPending(true)
    setError(null)
    try {
      await signOut()
    } catch (thrown) {
      setError(toApiError(thrown))
    } finally {
      setPending(false)
    }
  }

  return (
    <div className="flex items-center gap-3">
      <span className="hidden max-w-48 truncate text-sm text-ink-muted md:inline" title={state.session.user.email}>
        {state.session.user.email}
      </span>
      <button type="button" onClick={() => void onSignOut()} disabled={pending} className={linkClass}>
        {pending ? 'Signing out…' : 'Sign out'}
      </button>
      {error !== null && (
        <span role="alert" className="text-xs text-danger">
          Sign-out not confirmed{error.requestId === null ? '' : ` (request ${error.requestId})`}
        </span>
      )}
    </div>
  )
}

export function AppShell({ route, children }: AppShellProps) {
  return (
    <div className="flex min-h-svh flex-col">
      <a
        href="#page-title"
        className="sr-only z-50 bg-ink px-4 py-3 font-mono text-xs uppercase tracking-[0.12em] text-canvas focus:not-sr-only focus:fixed focus:top-3 focus:left-3"
      >
        Skip to main content
      </a>

      {typeof __DEMO__ !== 'undefined' && __DEMO__ && (
        <p role="note" className="bg-ink px-4 py-2 text-center font-mono text-xs tracking-[0.08em] text-canvas">
          Portfolio demo: sample data, runs entirely in your browser. Nothing is sent or stored.{' '}
          <a className="underline underline-offset-2" href="https://github.com/antoniodemax/opportunityOS">
            Source on GitHub
          </a>
        </p>
      )}

      <header className="border-b border-line bg-canvas/85 backdrop-blur-sm">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-4 py-3 sm:px-6">
          <Link to="/" className="flex items-center gap-2.5 rounded-[2px]" aria-label="Opportunity OS, briefing">
            <BrandMark />
            <span className="font-mono text-[0.8125rem] font-semibold tracking-[0.22em] text-ink">
              OPPORTUNITY<span className="text-signal">·</span>OS
            </span>
          </Link>
          <div className="flex items-center gap-5">
            <ServerReadout />
            <AccountControl />
          </div>
        </div>
      </header>

      <CapabilityBanner />

      <div className="mx-auto flex w-full max-w-7xl flex-1 flex-col gap-6 px-4 pt-5 pb-12 sm:px-6 lg:flex-row lg:gap-12 lg:pt-10">
        <aside className="lg:w-52 lg:shrink-0">
          <PrimaryNav current={route} />
        </aside>
        <main id="main" className="min-w-0 flex-1">
          {children}
        </main>
      </div>

      <footer className="border-t border-line">
        <div className="mx-auto flex max-w-7xl flex-col gap-3 px-4 py-6 text-sm text-ink-muted sm:flex-row sm:items-center sm:justify-between sm:px-6">
          <p className="max-w-xl">
            The system researches, ranks, explains and drafts. <span className="text-ink">You decide every application</span>{' '}
            submitted in your name.
          </p>
          {import.meta.env.DEV && (
            <Link to="/system/states" className="label hover:text-signal">
              Interface states
            </Link>
          )}
        </div>
      </footer>
    </div>
  )
}
