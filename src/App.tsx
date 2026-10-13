import { useEffect, useRef, type ReactNode } from 'react'
import { AppShell } from './app/AppShell.tsx'
import { usePathname } from './app/navigation.ts'
import { documentTitle, matchRoute, type RouteId } from './app/routes.ts'
import { AdminPage } from './features/admin/AdminPage.tsx'
import { CheckEmailPage } from './features/auth/CheckEmailPage.tsx'
import { ForgotPasswordPage } from './features/auth/ForgotPasswordPage.tsx'
import { PolicyPage } from './features/auth/PolicyPage.tsx'
import { RegisterPage } from './features/auth/RegisterPage.tsx'
import { ResetPasswordPage } from './features/auth/ResetPasswordPage.tsx'
import { SessionProvider } from './features/auth/SessionProvider.tsx'
import { SignInPage } from './features/auth/SignInPage.tsx'
import { VerifyEmailPage } from './features/auth/VerifyEmailPage.tsx'
import { BriefingPage } from './features/briefing/BriefingPage.tsx'
import { JobDetailPage } from './features/jobs/JobDetailPage.tsx'
import { OpportunitiesPage } from './features/jobs/OpportunitiesPage.tsx'
import { DeletionStatusPage } from './features/privacy/DeletionStatusPage.tsx'
import { PrivacyPage } from './features/privacy/PrivacyPage.tsx'
import { ProfilePage } from './features/profile/ProfilePage.tsx'
import { FeaturesProvider } from './features/system/FeaturesProvider.tsx'
import { InterfaceStatesPage } from './features/system/InterfaceStatesPage.tsx'
import { NotFoundPage } from './features/system/NotFoundPage.tsx'

const PAGES: Record<RouteId, () => ReactNode> = {
  briefing: () => <BriefingPage />,
  opportunities: () => <OpportunitiesPage />,
  profile: () => <ProfilePage />,
  privacy: () => <PrivacyPage />,
  admin: () => <AdminPage />,
  'sign-in': () => <SignInPage />,
  register: () => <RegisterPage />,
  'check-email': () => <CheckEmailPage />,
  'verify-email': () => <VerifyEmailPage />,
  'forgot-password': () => <ForgotPasswordPage />,
  'reset-password': () => <ResetPasswordPage />,
  'deletion-status': () => <DeletionStatusPage />,
  'job-detail': () => <JobDetailPage />,
  policy: () => <PolicyPage />,
  // Dev-only reference page: in production builds DEV is the constant false, so this branch
  // and the specimen page are removed from the bundle.
  system: import.meta.env.DEV ? () => <InterfaceStatesPage /> : () => <NotFoundPage />,
  'not-found': () => <NotFoundPage />,
}

function App() {
  const pathname = usePathname()
  const route = matchRoute(pathname, { includeDevRoutes: import.meta.env.DEV })
  // Previous pathname, not a "first render" flag: StrictMode runs effects twice on mount, and
  // keying on the route object would also refire on unrelated re-renders (review L7).
  const previousPathname = useRef<string | null>(null)

  useEffect(() => {
    document.title = documentTitle(matchRoute(pathname, { includeDevRoutes: import.meta.env.DEV }))
    const previous = previousPathname.current
    previousPathname.current = pathname
    // Only after a real client-side navigation: move focus to the new page's h1 so assistive
    // technology announces it. On first load the browser's default focus is correct.
    if (previous === null || previous === pathname) return
    document.getElementById('page-title')?.focus()
    window.scrollTo({ top: 0 })
  }, [pathname])

  return (
    <FeaturesProvider>
      <SessionProvider>
        <AppShell route={route}>{PAGES[route.id]()}</AppShell>
      </SessionProvider>
    </FeaturesProvider>
  )
}

export default App
