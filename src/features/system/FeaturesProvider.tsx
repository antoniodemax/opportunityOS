import { useCallback, type ReactNode } from 'react'
import { apiClient } from '../../api/client.ts'
import { getMetaFeatures } from '../../api/meta.ts'
import { useResource } from '../../lib/useResource.ts'
import { FeaturesContext } from './featuresContext.ts'

export function FeaturesProvider({ children }: { readonly children: ReactNode }) {
  const load = useCallback((signal: AbortSignal) => getMetaFeatures(apiClient, signal), [])
  const resource = useResource(load)
  return <FeaturesContext.Provider value={resource}>{children}</FeaturesContext.Provider>
}
