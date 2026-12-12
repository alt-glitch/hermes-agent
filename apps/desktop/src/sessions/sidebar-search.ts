/** Portal searches active and archived chats together, unless the user
 * explicitly selected the archive. Group and count after status filtering. */
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { NONE } from '../core/store'
import { useSources } from '../messaging/source-directory'
import type { ProfileSession } from './every-profile'
import { mergeSearch, useProfileSearches } from './search'
import { useShownRows } from './status'
import { isMessaging } from './view'

export type SidebarSearch = ReturnType<typeof useProfileSearches>[number] & {
  readonly matches: readonly ProfileSession[]
}

export const useSidebarSearch = (
  profiles: readonly string[],
  loaded: ReadonlyMap<string, readonly ProfileSession[]>,
  query: string,
) => {
  const { sessionView } = useServices()
  const { archived, hideMessaging } = useStore(sessionView)
  const { labels } = useSources()
  const pages = useProfileSearches(profiles, query, archived ? true : null)
  const rows = pages.flatMap(({ profile, rows: hits }) => {
    const local = (loaded.get(profile) ?? NONE).map(row => row.session)
    return mergeSearch(local, query, hits, profile)
      .filter(row => (!archived || row.archived) && !(hideMessaging && isMessaging(row, labels)))
      .map(session => ({ profile, session }))
  })
  const matches = Map.groupBy(useShownRows(rows), row => row.profile)
  return {
    pending: pages.some(page => page.loading),
    byProfile: new Map(
      pages.map(page => [
        page.profile,
        {
          ...page,
          matches: matches.get(page.profile) ?? NONE,
        },
      ]),
    ),
  }
}
