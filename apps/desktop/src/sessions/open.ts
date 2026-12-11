/** Opening a chat from a list row, and whether it is the one open now. */

import type { SessionId } from '@hermes/wire'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import type { ReadStore } from '../core/store'
import type { Transcript } from '../transcript/types'
import { shownStatus } from '../transcript/view'
import { chatName } from './title'

export const useOpenSession = (profile: string, session: string): { selected: boolean; go: () => void } => {
  const { route, navigate, backends } = useServices()
  const selected = useStore(route, r => r.kind === 'session' && r.session === session)
  const owner = profile === backends.home() ? null : { connection: 'local', profile }
  return { selected, go: () => navigate({ kind: 'session', session, owner }) }
}

export type RowState = 'working' | 'needs-input' | 'idle'

const NOTHING: ReadStore<null> = { get: () => null, subscribe: () => () => undefined }

/**
 * What a list row shows about a chat this window has open: its name (a new chat is named by its
 * first prompt before the server titles it) and whether it is working or waiting on the user.
 */
export const useRowLive = (
  profile: string,
  session: string,
): { readonly name: string | null; readonly state: RowState } => {
  const { conversations } = useServices()
  const live = conversations.peek(profile, session as SessionId)
  const store: ReadStore<Transcript | null> = live?.transcript ?? NOTHING
  const name = useStore(store, t => (t === null ? null : chatName(t)))
  const state = useStore(store, (t): RowState => {
    if (t === null) return 'idle'
    if (t.prompts.length > 0) return 'needs-input'
    return shownStatus(t).running ? 'working' : 'idle'
  })
  return { name, state }
}
