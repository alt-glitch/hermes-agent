import type { ModelCatalog } from '@hermes/wire'
import { useEffect } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'

/** Settings and every open composer share one catalog per profile. Credential
 * checks require a fresh answer, even when the picker already has a value. */
export const useScopeCatalog = (
  mode: 'picker' | 'fresh' = 'picker',
): [ModelCatalog | null, (next: ModelCatalog) => void] => {
  const { modelCatalog, settings } = useServices()
  const scope = useStore(settings.scope)
  const catalog = modelCatalog(scope)
  const state = useStore(catalog.state)
  useEffect(() => {
    if (mode === 'fresh' || catalog.state.get().status === 'idle') void catalog.load(scope)
  }, [catalog, scope, mode])
  const value = mode === 'fresh' && state.status !== 'ready' ? null : state.value
  return [value, next => catalog.push(scope, next)]
}
