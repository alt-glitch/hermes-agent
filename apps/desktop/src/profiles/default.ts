/** A saved Desktop choice belongs to the gateway that was selected when it
 * was made. The gateway's sticky profile remains the fallback. */
import { isProfileId, type Bridge, type ProfileChoiceView } from '@hermes/desktop-ipc'
import type { Profile } from '@hermes/wire'
import type { Backends } from '../app/backends'
import { createStore } from '../core/store'

export function defaultAgent(profiles: readonly Profile[], saved: ProfileChoiceView | null) {
  return (
    profiles.find(item => item.name === saved?.profile) ??
    profiles.find(item => item.active) ??
    profiles.find(item => item.name === 'default')
  )
}

export function profileChoice(bridge: Bridge, endpoint: Backends['terminal']) {
  const state = createStore<ProfileChoiceView | null>(null)
  // An environment override has no stable machine id. Never remember
  // a choice that could later identify an unrelated gateway.
  const target =
    endpoint && endpoint.gateway !== 'env'
      ? { gateway: endpoint.gateway, generation: endpoint.generation }
      : null
  const accept = (view: ProfileChoiceView) => {
    if (
      view.gateway === target?.gateway &&
      view.generation === target.generation &&
      view.revision > (state.get()?.revision ?? -1)
    )
      state.set(view)
  }
  if (target) bridge.on('profile.defaultChanged', accept)
  const load = async () => {
    if (target) accept(await bridge.invoke('profile.readDefault', target))
  }
  const change = async (profile: string, to?: string | null) => {
    if (!target) return
    if (!isProfileId(profile) || (to !== undefined && to !== null && !isProfileId(to)))
      throw new Error('Invalid profile name.')
    accept(
      await bridge.invoke('profile.changeDefault', {
        target,
        change: to === undefined ? { kind: 'choose', profile } : { kind: 'moved', profile, to },
      }),
    )
  }
  return { state, load, change }
}
