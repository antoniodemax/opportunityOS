// Read a one-time token from the URL fragment exactly once, then clear it from the address bar
// and the current history entry. The token lives only in this component's memory afterwards
// (never in storage, never in a URL the app requests). Browser-only.
import { useEffect, useRef, useState } from 'react'
import { clearFragmentFromUrl } from '../../app/navigation.ts'
import { readFragmentToken } from '../../lib/fragmentToken.ts'

export type FragmentToken = { readonly status: 'reading' } | { readonly status: 'missing' } | { readonly status: 'present'; readonly token: string }

export function useFragmentToken(): FragmentToken {
  const [state, setState] = useState<FragmentToken>({ status: 'reading' })
  // StrictMode re-runs effects with the same refs: the second run must not see a cleared hash
  // and overwrite the token with "missing".
  const read = useRef(false)
  useEffect(() => {
    if (read.current) return
    read.current = true
    const token = readFragmentToken(window.location.hash)
    clearFragmentFromUrl()
    setState(token === null ? { status: 'missing' } : { status: 'present', token })
  }, [])
  return state
}
