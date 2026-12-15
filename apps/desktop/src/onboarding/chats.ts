/** The chats this window has loaded across its agents (what the Chats panel lists), for the discovery
 *  surfaces' counts and the landing's "away" moment. */
import type { Session } from '@hermes/wire'
import { useMemo } from 'react'

import { useServices } from '../app/services'
import { combine } from '../core/store'
import { useStore } from '../core/react'

export interface LoadedChats {
  /** Every agent's first page has answered. */
  readonly ready: boolean
  readonly rows: readonly Session[]
  /** Some agent has more chats past what is loaded. */
  readonly more: boolean
}

export const useLoadedChats = (): LoadedChats => {
  const { profiles, sessions } = useServices()
  const agents = useStore(profiles.state, state => state.value?.profiles)
  const names = useMemo(() => (agents ?? []).map(agent => agent.name), [agents])
  const lists = useMemo(() => combine(names.map(name => sessions(name).state)), [names, sessions])
  const loaded = useStore(lists)
  return useMemo(
    () => ({
      ready: loaded.length > 0 && loaded.every(list => list.value !== null),
      rows: loaded.flatMap(list => list.value?.sessions ?? []),
      more: loaded.some(list => (list.value?.next ?? null) !== null),
    }),
    [loaded],
  )
}
