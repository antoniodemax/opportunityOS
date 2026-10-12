import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { getSession, logout, type Session } from '../../api/auth.ts'
import { apiClient } from '../../api/client.ts'
import { CLIENT_ERROR_CODES, toApiError } from '../../api/errors.ts'
import { SessionContext, type SessionApi, type SessionState } from './sessionContext.ts'

export function SessionProvider({ children }: { readonly children: ReactNode }) {
  const [state, setState] = useState<SessionState>({ status: 'checking' })
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    getSession(apiClient, controller.signal).then(
      (session) => {
        if (controller.signal.aborted) return
        apiClient.setCsrfToken(session.csrfToken)
        setState({ status: 'signed_in', session })
      },
      (thrown: unknown) => {
        const error = toApiError(thrown)
        if (controller.signal.aborted || error.code === CLIENT_ERROR_CODES.aborted) return
        // 401 = no session: a normal signed-out visitor. Anything else: we do not know.
        setState(error.status === 401 ? { status: 'anonymous' } : { status: 'unknown', error })
      },
    )
    return () => controller.abort()
  }, [attempt])

  // Any API call that comes back 401 UNAUTHENTICATED/SESSION_EXPIRED ends the UI session too.
  useEffect(() => apiClient.onSessionLost(() => setState({ status: 'anonymous' })), [])

  const signedIn = useCallback((session: Session) => {
    apiClient.setCsrfToken(session.csrfToken)
    setState({ status: 'signed_in', session })
  }, [])

  const signOut = useCallback(async () => {
    try {
      await logout(apiClient)
    } catch (thrown) {
      const error = toApiError(thrown)
      // Already signed out server-side is fine; anything else means we could not confirm it.
      if (error.status !== 401) throw error
    }
    apiClient.setCsrfToken(null)
    setState({ status: 'anonymous' })
  }, [])

  const refresh = useCallback(() => {
    setState({ status: 'checking' })
    setAttempt((n) => n + 1)
  }, [])

  const value = useMemo<SessionApi>(() => ({ state, signedIn, signOut, refresh }), [state, signedIn, signOut, refresh])
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>
}
