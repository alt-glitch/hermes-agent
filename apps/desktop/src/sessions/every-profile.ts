/** The loaded chats of several profiles at once, read through one store so React sees every change. */

import type { Session } from '@hermes/wire'
import { useMemo } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { combine, derive, NONE } from '../core/store'

export interface ProfileSession {
  readonly profile: string
  readonly session: Session
}

/**
 * Every listed profile's loaded chats, in profile order then list order. The profile list is keyed by
 * its names, so a new array with the same names keeps the same subscription.
 */
export const useEveryProfileSessions = (profiles: readonly string[]): readonly ProfileSession[] => {
  const services = useServices()
  const key = profiles.join('\n')
  const every = useMemo(() => {
    const lists = (key === '' ? NONE : key.split('\n')).map(profile =>
      derive(services.sessions(profile).state, state =>
        (state.value?.sessions ?? NONE).map(session => ({ profile, session })),
      ),
    )
    // Each derived list and the flattened whole are recomputed only when a source changed.
    return derive(combine(lists), all => all.flat())
  }, [key, services])
  return useStore(every)
}
