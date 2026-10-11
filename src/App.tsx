import { useEffect, useRef, type ReactNode } from 'react'
import { AppShell } from './app/AppShell.tsx'
import { usePathname } from './app/navigation.ts'
import { documentTitle, matchRoute, type RouteId } from './app/routes.ts'
import { AdminPage } from './features/admin/AdminPage.tsx'
import { SignInPage } from './features/auth/SignInPage.tsx'
import { BriefingPage } from './features/briefing/BriefingPage.tsx'
import { OpportunitiesPage } from './features/jobs/OpportunitiesPage.tsx'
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
  system: () => <InterfaceStatesPage />,
  'not-found': () => <NotFoundPage />,
}

function App() {
  const pathname = usePathname()
  const route = matchRoute(pathname)
  const firstRender = useRef(true)

  useEffect(() => {
    document.title = documentTitle(route)
    // After client-side navigation, move focus to the new page's h1 so assistive technology
    // announces it. Not on first load: the browser's default focus is correct there.
    if (firstRender.current) {
      firstRender.current = false
      return
    }
    document.getElementById('page-title')?.focus()
    window.scrollTo({ top: 0 })
  }, [route])

  return (
    <FeaturesProvider>
      <AppShell route={route}>{PAGES[route.id]()}</AppShell>
    </FeaturesProvider>
  )
}

export default App
