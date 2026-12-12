/** Opening a chat from a list row, and whether it is the one open now. */

import type { SessionId } from '@hermes/wire'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { markChat, openChat, openChatTab, openChatWindow } from '../menus/session-actions'
import type { LiveState } from './view'
import type { ReadStore } from '../core/store'
import type { Transcript } from '../transcript/types'
import { chatName } from './title'
import type { SearchRow } from './search'

export const useOpenSession = (profile: string, row: SearchRow) => {
  const services = useServices()
  const { route, backends } = services
  const session = row.id
  const selected = useStore(
    route,
    r => r.kind === 'session' && r.session === session && (r.owner?.profile ?? backends.home()) === profile,
  )
  const go = (event: Pick<MouseEvent, 'ctrlKey' | 'metaKey' | 'shiftKey'>) => {
    const chat = { profile, session }
    const modified = event.ctrlKey || event.metaKey
    if (modified && event.shiftKey) return void openChatWindow(services, chat)
    if (modified) openChatTab(services, chat)
    else openChat(services, chat)
    services.workspace.tabs
      .find(profile, session)
      ?.reveal.set(row.match?.kind === 'message' ? row.match.message : null)
    if (row.unread) void markChat(services, chat, false)
  }
  return { selected, go }
}

const NOTHING: ReadStore<null> = { get: () => null, subscribe: () => () => undefined }

/**
 * What a list row shows about a chat this window has open: its name (a new chat is named by its
 * first prompt before the server titles it) and whether it is working or waiting on the user.
 */
export const useRowLive = (
  profile: string,
  session: SessionId,
): { readonly name: string | null; readonly state: LiveState } => {
  const { conversations } = useServices()
  const live = conversations.peek(profile, session)
  const store: ReadStore<Transcript | null> = live?.transcript ?? NOTHING
  const name = useStore(store, t => (t === null ? null : chatName(t)))
  const state = useStore(
    conversations.statuses(profile),
    (states): LiveState => states.get(session) ?? 'idle',
  )
  return { name, state }
}
