/** The chat lists' rows, after the Filters menu's view (`view.ts`). */

import type { Session } from '@hermes/wire'
import { useEffect } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { NONE } from '../core/store'
import { applyView } from './view'

/** One profile's chats as the list shows them: its loaded page, archived ones when asked, in the view's order. */
export const useListed = (profile: string): readonly Session[] => {
  const { sessions, archivedSessions, sessionView } = useServices()
  const view = useStore(sessionView)
  const listed = useStore(sessions(profile).state, s => s.value?.sessions ?? NONE)
  const archive = archivedSessions(profile)
  const archived = useStore(archive.state, s => s.value?.sessions ?? NONE)
  useEffect(() => {
    if (view.archived) void archive.load(profile)
  }, [view.archived, archive, profile])
  return applyView(
    view,
    view.archived ? [...listed, ...archived.filter(a => !listed.some(l => l.id === a.id))] : listed,
  )
}
