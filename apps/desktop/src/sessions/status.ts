import { useMemo } from 'react'
import { useServices } from '../app/services'
import { isEmptyDraft } from '../composer/draft'
import { createDrafts } from '../composer/drafts'
import { rowKey, type ProfileSession } from './every-profile'
import { useStore } from '../core/react'
import { showsState } from './view'
import { combine, type ReadStore } from '../core/store'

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
