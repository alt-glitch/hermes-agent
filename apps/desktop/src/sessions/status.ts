import { useMemo } from 'react'
import { useServices } from '../app/services'
import { isEmptyDraft } from '../composer/draft'
import { createDrafts } from '../composer/drafts'
import { rowKey, type ProfileSession } from './every-profile'
import { useStore } from '../core/react'
import { showsState, statusRank } from './view'
import { combine, type ReadStore } from '../core/store'

/** Filter before grouping, so hidden chats don't leave counts or section headings.
 * A saved draft may not have an open tab. Read storage only when draft and idle differ. */
export const useShownRows = (rows: readonly ProfileSession[]): readonly ProfileSession[] => {
  const { sessionView, workspace, kv, backends, conversations } = useServices()
  const view = useStore(sessionView)
  const sort = view.ordering === 'status'
  const needsDraft = sort || view.status.includes('draft') !== view.status.includes('idle')
  const deck = useStore(workspace.tabs.state, tabs => (needsDraft ? tabs : null))
  const source = useMemo<ReadStore<readonly (number | null)[] | null>>(() => {
    if (!view.status.length && !sort) return NOTHING
    const editors = new Map(
      deck?.groups.flatMap(group => group.tabs.map(tab => [tab.key, tab.buffer.state] as const)),
    )
    const drafts = deck && createDrafts(kv)
    return combine(
      rows.map<ReadStore<number | null>>(row => {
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
            if (!showsState(view, state, row.session.unread, draft)) return null
            return sort ? statusRank(state, row.session.unread, draft) : 0
          },
        }
      }),
    )
  }, [rows, view, sort, deck, kv, backends, conversations])
  const shown = useStore(source)
  if (!shown) return rows
  const matches = rows.flatMap((row, index) => {
    const rank = shown[index]
    return rank === null || rank === undefined ? [] : [{ row, rank }]
  })
  if (sort)
    matches.sort((a, b) => a.rank - b.rank || b.row.session.last_active_at - a.row.session.last_active_at)
  return matches.map(match => match.row)
}

const NOTHING: ReadStore<null> = { get: () => null, subscribe: () => () => undefined }
