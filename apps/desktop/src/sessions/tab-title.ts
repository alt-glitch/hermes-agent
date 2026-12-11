/** The open chat's tab title, the same in both shells. */

import type { SessionId } from '@hermes/wire'

import { useServices } from '../app/services'
import { NONE, type ReadStore } from '../core/store'
import { useStore } from '../core/react'
import type { Transcript } from '../transcript/types'
import { chatName, sessionTitle } from './title'

/** The tab of a chat not yet sent is named this in every language (main: not in the catalog). */
export const NEW_SESSION_TITLE = 'New session'

const NO_TRANSCRIPT: ReadStore<Transcript | null> = { get: () => null, subscribe: () => () => undefined }

/** The words typed into the new chat's composer, which main shows on its tab; null when none. */
export const useNewChatDraft = (): string | null => {
  const { newChatDraft } = useServices()
  const words = useStore(newChatDraft).trim()
  return words === '' ? null : words
}

/** Its title, else its first prompt, else its list row's name, else the new-chat name. */
export const useTabTitle = (): string => {
  const { route, sessions, backends, conversations } = useServices()
  const current = useStore(route)
  const profile = current.kind === 'session' ? (current.owner?.profile ?? backends.home()) : backends.home()
  const rows = useStore(sessions(profile).state, state => state.value?.sessions ?? NONE)
  const live = current.kind === 'session' ? conversations.peek(profile, current.session as SessionId) : null
  const named = useStore(live?.transcript ?? NO_TRANSCRIPT, t => (t === null ? null : chatName(t)))
  if (current.kind !== 'session') return NEW_SESSION_TITLE
  const row = rows.find(session => session.id === current.session)
  return named ?? (row === undefined ? NEW_SESSION_TITLE : sessionTitle(row))
}
