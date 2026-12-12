/** Search each profile independently. Local rows appear immediately, then follow the server's ranking. */

import type { ConversationHit, ConversationPage, Cursor, SearchMatch, Session } from '@hermes/wire'
import { useEffect, useMemo } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { combine, derive, NONE } from '../core/store'
import { sessionPages } from './pages'
import { sessionTitle } from './title'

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
  profile = '',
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
    const fields = [profile, row.id, sessionTitle(row), row.preview, row.cwd ?? '', row.source]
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

/** Keep cursors profile-local, but read all their states together. The sidebar
 * must know if any result, retry or pending request rules out its empty note. */
export const useProfileSearches = (profiles: readonly string[], query: string, archived: boolean | null) => {
  const { backends, sessions, archivedSessions } = useServices()
  const text = query.trim()
  const key = text ? profiles.join('\n') : ''
  const queries = useMemo(() => {
    const names = key ? key.split('\n') : NONE
    return names.map(profile => {
      const pages = searchPages(async after => {
        const client = await backends.client(backends.attached(profile).get() ? profile : null)
        return client.call('sessions.query', {
          profile,
          text,
          sort: 'discovery',
          after,
          limit: 50,
          filters: [{ kind: 'archived', value: archived }],
        })
      }, profile)
      const state = derive(pages.state, page => ({
        profile,
        rows: page.rows,
        loading: page.status === 'idle' || page.status === 'loading',
        failed: page.status === 'failed',
        more: page.next !== null || page.status === 'failed' ? pages.more : null,
      }))
      return { profile, state, refresh: pages.refresh }
    })
  }, [backends, key, text, archived])
  const states = useMemo(() => combine(queries.map(entry => entry.state)), [queries])
  useEffect(() => {
    // A change outside a loaded window still invalidates that profile's hits.
    const stops = queries.map(({ profile, refresh }) => {
      const lists = archived === false ? [sessions] : [sessions, archivedSessions]
      const revisions = combine(lists.map(list => derive(list(profile).state, state => state.value)))
      let previous = revisions.get()
      let timer = setTimeout(() => void refresh(), DEBOUNCE_MS)
      const stop = revisions.subscribe(() => {
        const next = revisions.get()
        if (next === previous) return
        previous = next
        clearTimeout(timer)
        timer = setTimeout(() => void refresh(), DEBOUNCE_MS)
      })
      return () => {
        clearTimeout(timer)
        stop()
      }
    })
    return () => stops.forEach(stop => stop())
  }, [queries, sessions, archivedSessions, archived])
  return useStore(states)
}

/** Chat management searches only the selected profile's active list. */
export const useSessionSearch = (profile: string, loaded: readonly Session[], query: string) => {
  const [page] = useProfileSearches([profile], query, false)
  return {
    rows: mergeSearch(loaded, query, page?.rows ?? NONE).filter(row => !row.archived),
    loading: page?.loading ?? false,
    failed: page?.failed ?? false,
    more: page?.more ?? null,
  }
}
