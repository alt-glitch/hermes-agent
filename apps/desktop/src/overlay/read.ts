/**
 * A page's read of the backend, owned by the page while it is shown: one `Resource` made when the
 * page mounts, loaded at once and again on `reload()`. Only the newest read commits (T7).
 */

import { useEffect, useState } from 'react'

import { createResource, type Resource, type ResourceState } from '../core/latest'
import { useStore } from '../core/react'

export interface PageRead<T> {
  readonly state: ResourceState<T>
  reload(): Promise<void>
}

const SCOPE = 'page'

export const usePageRead = <T>(read: () => Promise<T>): PageRead<T> => {
  const [resource] = useState<Resource<T>>(() => createResource(read))
  const state = useStore(resource.state)
  useEffect(() => {
    void resource.load(SCOPE)
  }, [resource])
  return { state, reload: () => resource.load(SCOPE) }
}
