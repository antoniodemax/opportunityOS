import type { ApiError } from '../../api/errors.ts'

/** 401 REAUTH_REQUIRED: the session is valid, only a password re-entry is needed (API_SPEC 1.2). */
export function needsReauth(error: ApiError): boolean {
  return error.status === 401 && error.code === 'REAUTH_REQUIRED'
}
