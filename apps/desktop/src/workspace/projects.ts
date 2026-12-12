/** One project list per agent on this connection. Opening a menu for another
 * agent must not change the projects visible in an existing pane. */
import type { Projects } from '@hermes/wire'
import type { Backends } from '../app/backends'
import { createResource } from '../core/latest'

const projectList = (backends: Backends, profile: string) => {
  const resource = createResource<Projects>(async () =>
    (await backends.client()).call('projects.list', { profile }),
  )
  const reload = () => resource.load(profile)
  const ensure = () => {
    const { status } = resource.state.get()
    if (status === 'idle' || status === 'failed') void reload()
  }
  return { state: resource.state, reload, ensure }
}

export const projectLists = (backends: Backends) => {
  const lists = new Map<string, ReturnType<typeof projectList>>()
  const resource = (profile: string) => {
    let list = lists.get(profile)
    if (!list) {
      list = projectList(backends, profile)
      lists.set(profile, list)
    }
    return list
  }
  return Object.assign(resource, { retire: (profile: string) => lists.delete(profile) })
}
