import { createContext, useContext } from 'react'
import type { MetaFeatures } from '../../api/meta.ts'
import type { Resource } from '../../lib/useResource.ts'

/** Server capability report (EP-META-01), loaded once per page load. UX hint only. */
export const FeaturesContext = createContext<Resource<MetaFeatures> | null>(null)

export function useFeatures(): Resource<MetaFeatures> {
  const value = useContext(FeaturesContext)
  if (value === null) throw new Error('useFeatures() must be used inside <FeaturesProvider>')
  return value
}
