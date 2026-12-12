/** Opening a chat from a list row, and whether it is the one open now. */

import type { Session, SessionId } from '@hermes/wire'
import { useMemo } from 'react'

import { useServices } from '../app/services'
import { isEmptyDraft } from '../composer/draft'
import { createDrafts } from '../composer/drafts'
import { owner, refKey } from '../core/ids'
import { useStore } from '../core/react'
import { markChat, openChat } from '../menus/session-actions'
import { showsState, type LiveState } from './view'
import type { ReadStore } from '../core/store'
import type { Transcript } from '../transcript/types'
import { shownStatus } from '../transcript/view'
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
  const go = () => {
    const chat = { profile, session }
    openChat(services, chat)
    services.workspace.tabs
      .find(profile, session)
      ?.reveal.set(row.match?.kind === 'message' ? row.match.message : null)
    if (row.unread) void markChat(services, chat, false)
  }
  return { selected, go }
}

/** A saved draft may not have an open tab. Read storage only when this filter is on. */
export const useShown = (profile: string, row: Session, live: LiveState) => {
  const { sessionView, workspace, kv, backends } = useServices()
  const view = useStore(sessionView)
  const filter = view.status.includes('draft')
  const tab = useStore(workspace.tabs.state, () =>
    filter ? workspace.tabs.find(profile, row.id) : undefined,
  )
  const source = useMemo<ReadStore<boolean>>(() => {
    if (!filter) return { get: () => false, subscribe: () => () => undefined }
    if (tab) {
      const { state } = tab.buffer
      return {
        subscribe: state.subscribe,
        get: () => state.get().files.length > 0 || !isEmptyDraft(state.get().draft),
      }
    }
    const saved = createDrafts(kv)
    const key = refKey({ owner: owner(backends.connection, profile), sessionId: row.id })
    return {
      subscribe: listener => saved.subscribe(key, listener),
      get: () => {
        const entry = saved.read(key)
        return !!entry?.files?.length || (!!entry?.draft && !isEmptyDraft(entry.draft))
      },
    }
  }, [filter, tab, kv, backends, profile, row.id])
  const draft = useStore(source)
  return showsState(view, live, row.unread, draft)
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
  const state = useStore(store, (t): LiveState => {
    if (t === null) return 'idle'
    if (t.prompts.length > 0) return 'needs-input'
    return shownStatus(t).running ? 'working' : 'idle'
  })
  return { name, state }
}
