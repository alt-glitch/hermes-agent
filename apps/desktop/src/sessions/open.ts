/** Opening a chat from a list row, and whether it is the one open now. */

import type { SessionId } from '@hermes/wire'
import { useMemo } from 'react'

import { useServices } from '../app/services'
import { isEmptyDraft } from '../composer/draft'
import { createDrafts } from '../composer/drafts'
import { rowKey, type ProfileSession } from './every-profile'
import { useStore } from '../core/react'
import { markChat, openChat } from '../menus/session-actions'
import { showsState, type LiveState } from './view'
import { combine, type ReadStore } from '../core/store'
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

/** Filter before grouping, so hidden chats don't leave counts or section headings.
 * A saved draft may not have an open tab. Only read storage for the draft filter. */
export const useShownRows = (rows: readonly ProfileSession[]): readonly ProfileSession[] => {
  const { sessionView, workspace, kv, backends, conversations } = useServices()
  const view = useStore(sessionView)
  const deck = useStore(workspace.tabs.state, tabs => (view.status.includes('draft') ? tabs : null))
  const source = useMemo<ReadStore<readonly boolean[] | null>>(() => {
    if (!view.status.length) return NOTHING
    const editors = new Map(
      deck?.groups.flatMap(group => group.tabs.map(tab => [tab.key, tab.buffer.state] as const)),
    )
    const drafts = deck && createDrafts(kv)
    return combine(
      rows.map<ReadStore<boolean>>(row => {
        const live = conversations.statuses(row.profile)
        const key = drafts ? rowKey(backends.connection, row) : ''
        const editor = editors.get(key)
        return {
          subscribe: listener => {
            const stop = live.subscribe(listener)
            const release = editor ? editor.subscribe(listener) : drafts?.subscribe(key, listener)
            return () => {
              stop()
              release?.()
            }
          },
          get: () => {
            const state = live.get().get(row.session.id) ?? 'idle'
            const entry = editor?.get() ?? drafts?.read(key)
            const draft = !!entry?.files?.length || (!!entry?.draft && !isEmptyDraft(entry.draft))
            return showsState(view, state, row.session.unread, draft)
          },
        }
      }),
    )
  }, [rows, view, deck, kv, backends, conversations])
  const shown = useStore(source)
  return shown ? rows.filter((_, index) => shown[index]) : rows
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
