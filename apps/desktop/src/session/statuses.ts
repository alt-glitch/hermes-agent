/** Live sidebar state for conversations this window already follows. One profile's
 * statuses never subscribe to another profile or open a gateway to inspect a row. */
import type { Activity, SessionId } from '@hermes/wire'
import { createStore, type Store } from '../core/store'
import type { Transcript } from '../transcript/types'
import { shownStatus } from '../transcript/view'

export type ActiveState = 'needs-input' | 'working' | 'running'
export type Statuses = ReadonlyMap<SessionId, ActiveState>

export const liveState = (transcript: Transcript, activity: Activity): ActiveState | null => {
  if (transcript.prompts.length) return 'needs-input'
  if (shownStatus(transcript).running) return 'working'
  if (activity.processes.some(process => process.state.kind === 'running')) return 'running'
  return activity.delegations.some(tree =>
    tree.children.some(child => child.state.kind === 'running' || child.state.kind === 'queued'),
  )
    ? 'running'
    : null
}

/** Only publish transitions. Token deltas and output chunks leave the map unchanged. */
export const createStatuses = () => {
  const profiles = new Map<string, Store<Statuses>>()
  const statuses = (profile: string) => {
    let store = profiles.get(profile)
    if (!store) {
      store = createStore<Statuses>(new Map())
      profiles.set(profile, store)
    }
    return store
  }
  const update = (profile: string, id: SessionId, state: ActiveState | null) => {
    const store = statuses(profile)
    if ((store.get().get(id) ?? null) === state) return
    const next = new Map(store.get())
    if (state) next.set(id, state)
    else next.delete(id)
    store.set(next)
  }
  return { statuses, update }
}
