/** Search a single profile. Local rows appear immediately, then follow the server's ranking. */

import type { ConversationHit, ConversationPage, Cursor, SearchMatch, Session } from '@hermes/wire'
import { useEffect, useMemo } from 'react'

import { useServices } from '../app/services'
import { useSources } from '../messaging/source-directory'
import { useStore } from '../core/react'
import { derive, NONE } from '../core/store'
import { sessionPages } from './pages'
import { sessionTitle } from './title'
import { isMessaging } from './view'

const DEBOUNCE_MS = 200

/** Only a search result carries a reason for matching. Never save it to the session list. */
export type SearchRow = Session & { readonly match?: SearchMatch }

const searchRow = ({ session, match }: ConversationHit): SearchRow => {
  if (!match) return session
  const preview = match.kind === 'message' ? match.snippet.trim() || session.preview : session.preview
  return { ...session, preview, match }
}

/** A loaded row has fresher metadata than its search hit. IDs are unique within this profile. */
export const mergeSearch = (
  loaded: readonly Session[],
  query: string,
  hits: readonly SearchRow[],
): SearchRow[] => {
  const needle = query.trim().toLowerCase()
  if (!needle) return []
  const current = new Map(loaded.map(row => [row.id, row]))
  const out = new Map<Session['id'], SearchRow>()
  for (const hit of hits) {
    const row = current.get(hit.id) ?? hit
    out.set(row.id, hit.match ? { ...row, match: hit.match } : row)
  }
  for (const row of loaded) {
    if (out.has(row.id)) continue
    const fields = [row.id, sessionTitle(row), row.preview, row.cwd ?? '', row.source]
    if (fields.some(value => value.toLowerCase().includes(needle))) out.set(row.id, row)
  }
  return [...out.values()]
}

/** One query owns its cursor. Use the same retry and refresh semantics as the full list. */
export const searchPages = (fetch: (after: Cursor | null) => Promise<ConversationPage>, profile = '') => {
  const pages = sessionPages<SearchRow>(profile, async after => {
    const { rows, next } = await fetch(after)
    return { sessions: rows.map(searchRow), next }
  })
  const state = derive(pages.state, page => ({
    status: page.status,
    rows: page.value?.sessions ?? NONE,
    next: page.value?.next ?? null,
  }))
  const refresh = () => pages.load(profile)
  const more = () => {
    const { status } = state.get()
    if (status === 'idle') return refresh()
    if (status === 'failed') return pages.retry()
    return pages.more()
  }
  return { state, more, refresh }
}

/** Chat management searches its active list. The Portal sidebar searches both
 * active and archived chats unless the user selected the archive explicitly. */
export const useSessionSearch = (
  profile: string,
  loaded: readonly Session[],
  query: string,
  { archived = false, hideMessaging = false }: { archived?: boolean | null; hideMessaging?: boolean } = {},
) => {
  const { backends, sessions, archivedSessions } = useServices()
  const { labels } = useSources()
  const text = query.trim()
  // A change outside the loaded window must still invalidate older server hits.
  const revision = useStore(sessions(profile).state, state => (text ? state.value : null))
  const archiveRevision = useStore(archivedSessions(profile).state, state =>
    text && archived !== false ? state.value : null,
  )
  // Each profile and query has its own store. A late reply can only populate its old store.
  const pages = useMemo(
    () =>
      searchPages(async after => {
        const client = await backends.client(backends.attached(profile).get() ? profile : null)
        return client.call('sessions.query', {
          profile,
          text,
          sort: 'discovery',
          after,
          limit: 50,
          filters: [{ kind: 'archived', value: archived }],
        })
      }, profile),
    [backends, profile, text, archived],
  )
  const page = useStore(pages.state)
  useEffect(() => {
    if (!text) return undefined
    const timer = setTimeout(() => void pages.refresh(), DEBOUNCE_MS)
    return () => clearTimeout(timer)
  }, [pages, text, revision, archiveRevision])
  const rows = mergeSearch(loaded, text, page.rows)
  return {
    rows: rows.filter(
      row => (archived === null || row.archived === archived) && !(hideMessaging && isMessaging(row, labels)),
    ),
    loading: page.status === 'loading',
    failed: page.status === 'failed',
    more: page.next !== null || page.status === 'failed' ? pages.more : null,
  }
}
