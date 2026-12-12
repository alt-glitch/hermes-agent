import type { ModelCatalog } from '@hermes/wire'
import { useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'

/** The home profile already has a catalog for its pickers. Credential status
 * needs a fresh answer, even at home. A pending or failed read yields no verdict. */
export const useScopeCatalog = (
  mode: 'picker' | 'fresh' = 'picker',
): [ModelCatalog | null, (next: ModelCatalog) => void] => {
  const { models, backends, settings } = useServices()
  const scope = useStore(settings.scope)
  const cached = scope === backends.home() && mode === 'picker'
  const own = useStore(models.state, state => state.value)
  const [other, setOther] = useState<ModelCatalog | null>(null)
  useEffect(() => {
    setOther(null)
    if (cached) return
    let live = true
    void backends
      .client(scope)
      .then(client => client.call('models.list'))
      .then(
        next => live && setOther(next),
        () => undefined,
      )
    return () => {
      live = false
    }
  }, [backends, cached, scope])
  const update = (next: ModelCatalog): void => (cached ? models.push(scope, next) : setOther(next))
  return [cached ? own : other, update]
}
