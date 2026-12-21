import { useState, type ReactNode } from 'react'
import { toApiError, type ApiError } from '../api/errors.ts'
import { useSession } from '../features/auth/sessionContext.ts'
import { CapabilityBanner } from '../features/system/CapabilityBanner.tsx'
import { useFeatures } from '../features/system/featuresContext.ts'
import { LogoMark, Logo } from '../components/brand/Logo.tsx'
import { ThemeSwitch } from '../components/ui/ThemeSwitch.tsx'
import { Link } from './Link.tsx'
import { ROUTES, type RouteDef } from './routes.ts'

interface AppShellProps {
  readonly route: RouteDef
  readonly children: ReactNode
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

const NAV_ICONS: Readonly<Record<string, string>> = {
  briefing: 'M4 13h6V4H4zM14 20h6v-9h-6zM4 20h6v-4H4zM14 7h6V4h-6z',
  opportunities: 'M9 6V5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v1M4 7h16v12H4zM4 12h16',
  profile: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM5 20a7 7 0 0 1 14 0',
  privacy: 'M12 3l7 3v5c0 5-3 8-7 10-4-2-7-5-7-10V6z',
  admin: 'M4 6h16M4 12h16M4 18h16',
}

function NavIcon({ id }: { readonly id: string }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" className="size-[1.125rem] shrink-0" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d={NAV_ICONS[id] ?? NAV_ICONS.admin} />
    </svg>
  )
}

function PrimaryNav({ current }: { readonly current: RouteDef }) {
  const { state } = useFeatures()
  // UX hint only: the server returns 404 for admin routes when they are disabled.
  const showAdmin = state.status === 'success' && state.data.adminApi
  const items = ROUTES.filter((route) => route.nav !== null && (route.id !== 'admin' || showAdmin))
  // The job detail page lives under Jobs in the navigation.
  const currentNavId = current.id === 'job-detail' ? 'opportunities' : current.id

  return (
    <nav aria-label="Primary">
      <ul className="flex gap-1 overflow-x-auto lg:flex-col lg:overflow-visible">
        {items.map((route) => {
          const active = route.id === currentNavId
          return (
            <li key={route.id} className="shrink-0">
              <Link
                to={route.path}
                aria-current={active ? 'page' : undefined}
                className={`flex min-h-10 items-center gap-3 rounded-lg px-3 text-sm transition-colors ${
                  active
                    ? 'bg-signal-wash font-semibold text-signal'
                    : 'text-ink-muted hover:bg-surface-sunk hover:text-ink'
                }`}
              >
                <NavIcon id={route.id} />
                {route.nav?.label}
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
    'inline-flex min-h-10 items-center rounded-lg px-3 text-sm font-medium text-ink hover:bg-surface-sunk hover:text-signal'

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
    <div className="flex items-center gap-2 lg:flex-col lg:items-stretch">
      <span className="hidden min-w-0 items-center gap-2.5 px-3 py-1 md:flex" title={state.session.user.email}>
        <span aria-hidden="true" className="grid size-8 shrink-0 place-items-center rounded-full bg-sun-wash text-sm font-bold text-ink">
          {state.session.user.email.charAt(0).toUpperCase()}
        </span>
        <span className="truncate text-sm text-ink-muted">{state.session.user.email}</span>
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
    <div className="min-h-svh lg:grid lg:grid-cols-[15.5rem_minmax(0,1fr)]">
      <a
        href="#page-title"
        className="sr-only z-50 rounded-lg bg-signal px-4 py-3 text-sm text-signal-ink focus:not-sr-only focus:fixed focus:top-3 focus:left-3"
      >
        Skip to main content
      </a>

      <aside className="sky sticky top-0 z-20 lg:flex lg:h-svh lg:flex-col">
        <div className="flex items-center justify-between gap-3 px-4 py-3 lg:px-5 lg:pt-6 lg:pb-8">
          <Link to="/" className="rounded-lg" aria-label="Opportunity OS, overview">
            <Logo />
          </Link>
          <div className="lg:hidden">
            <AccountControl />
          </div>
        </div>
        <div className="px-3 pb-2 lg:flex-1 lg:pb-0">
          <PrimaryNav current={route} />
        </div>
        <div className="hidden space-y-3 border-t border-line px-2 py-4 lg:block">
          <div className="px-3">
            <ThemeSwitch />
          </div>
          <div className="px-3">
            <ServerReadout />
          </div>
          <AccountControl />
        </div>
      </aside>

      <div className="horizon flex min-w-0 flex-col">
        {typeof __DEMO__ !== 'undefined' && __DEMO__ && (
          <p role="note" className="border-b border-line/70 px-4 py-2 text-center text-sm text-ink">
            Portfolio demo with sample data. It runs in your browser; nothing is sent or stored.{' '}
            <a className="font-semibold underline underline-offset-2" href="https://github.com/antoniodemax/opportunityOS">
              View the source
            </a>
          </p>
        )}
        <CapabilityBanner />

        <main id="main" className="mx-auto w-full max-w-6xl flex-1 px-4 pt-6 pb-12 sm:px-8 lg:pt-10">
          {children}
        </main>

        <footer className="border-t border-line">
          <div className="mx-auto flex max-w-6xl flex-col gap-3 px-4 py-5 text-sm text-ink-muted sm:flex-row sm:items-center sm:justify-between sm:px-8">
            <p className="flex items-center gap-2">
              <LogoMark className="size-5" />
              Opportunity OS finds, ranks and explains jobs. You decide every application.
            </p>
            <div className="w-56 lg:hidden">
              <ThemeSwitch />
            </div>
            {import.meta.env.DEV && (
              <Link to="/system/states" className="label hover:text-signal">
                Interface states
              </Link>
            )}
          </div>
        </footer>
      </div>
    </div>
  )
}
