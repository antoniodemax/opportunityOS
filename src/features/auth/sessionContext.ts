import { createContext, useContext } from 'react'
import type { ApiError } from '../../api/errors.ts'
import type { Session } from '../../api/auth.ts'

/**
 * Who is signed in, as last reported by the server (EP-AUTH-06). UX only: every route is
 * authorized server-side. `unknown` means the check itself failed (server unreachable), which
 * is shown as such rather than guessed as signed out.
 */
export type SessionState =
  | { readonly status: 'checking' }
  | { readonly status: 'anonymous' }
  | { readonly status: 'signed_in'; readonly session: Session }
  | { readonly status: 'unknown'; readonly error: ApiError }

export interface SessionApi {
  readonly state: SessionState
  /** After a successful login: keeps the CSRF token in the API client's memory only. */
  readonly signedIn: (session: Session) => void
  readonly signOut: () => Promise<void>
  readonly refresh: () => void
}

export const SessionContext = createContext<SessionApi | null>(null)

export function useSession(): SessionApi {
  const value = useContext(SessionContext)
  if (value === null) throw new Error('useSession() must be used inside <SessionProvider>')
  return value
}
