/** The model catalog of the profile the scoped settings pages edit. */

import type { ModelCatalog } from '@hermes/wire'
import { useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'

/** The scoped profile's model catalog: the window's own when it is the home profile, else read
 *  from that profile's server (and re-read after an Apply there). */
export const useScopeCatalog = (): [ModelCatalog | null, (next: ModelCatalog) => void] => {
  const { models, backends, settings } = useServices()
  const scope = useStore(settings.scope)
  const home = backends.home()
  const own = useStore(models.state, state => state.value)
  const [other, setOther] = useState<ModelCatalog | null>(null)
  useEffect(() => {
    setOther(null)
    if (scope === home) return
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
  }, [backends, home, scope])
  const update = (next: ModelCatalog): void => (scope === home ? models.push(home, next) : setOther(next))
  return [scope === home ? own : other, update]
}
