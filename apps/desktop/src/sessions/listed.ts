/** One pass over the profile pages supplies the machine, agent and pinned shelves.
 * Keep the unfiltered rows for branch filing and for merging server search hits. */
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { useEveryProfileSessions } from './every-profile'
import { useShownRows } from './status'
import { onChatList } from './view'

export const useListed = (profiles: readonly string[]) => {
  const { sessionView } = useServices()
  const view = useStore(sessionView)
  const filtering = view.archived || !!view.status.length
  const { rows, incomplete, pending } = useEveryProfileSessions(profiles)
  const visible = useShownRows(rows)
  const listed = Map.groupBy(rows, row => row.profile)
  const matches = Map.groupBy(
    visible.filter(row => onChatList(view, row.session)),
    row => row.profile,
  )
  return {
    pending,
    incomplete,
    listed,
    matches,
    pinned: view.archived ? [] : visible.filter(({ session }) => session.pinned && !session.archived),
    include: (profile: string) => !filtering || matches.has(profile) || incomplete.has(profile),
  }
}
