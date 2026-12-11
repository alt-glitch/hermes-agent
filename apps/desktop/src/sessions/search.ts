/**
 * Chat-list search, as main's sidebars do it: the loaded rows that hold the query (id, name,
 * preview, folder, source) show at once; a full-text search of every message (`sessions.search`,
 * per profile, 200 ms after the last keystroke, the newest query winning, T7) then decides the
 * order and brings in chats older than the loaded page. Rows the server did not return but the
 * list holds stay after its hits.
 */

import type { Session } from '@hermes/wire'
import { useEffect, useMemo } from 'react'

import { useServices } from '../app/services'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { sessionTitle } from './title'

/** One chat a search returned, with the profile whose server holds it. */
export interface Found {
  readonly profile: string
  readonly session: Session
}

const DEBOUNCE_MS = 200

export const matchesSearch = (session: Session, query: string): boolean => {
  const needle = query.trim().toLowerCase()
  if (needle === '') return true
  return [session.id, sessionTitle(session), session.preview, session.cwd ?? '', session.source].some(value =>
    value.toLowerCase().includes(needle),
  )
}

/**
 * The rows for `query`: while the server has not answered (`hits` null), the loaded rows that
 * match; then the server's hits in its order (a loaded row stands in for its hit), then the loaded
 * matches it did not return.
 */
export const mergeSearch = (
  loaded: readonly Found[],
  query: string,
  hits: readonly Found[] | null,
): Found[] => {
  const key = (found: Found): string => `${found.profile}\n${found.session.id}`
  const local = loaded.filter(found => matchesSearch(found.session, query))
  if (hits === null) return local
  const byKey = new Map(loaded.map(found => [key(found), found]))
  const out = new Map<string, Found>()
  for (const hit of hits) if (!out.has(key(hit))) out.set(key(hit), byKey.get(key(hit)) ?? hit)
  for (const found of local) if (!out.has(key(found))) out.set(key(found), found)
  return [...out.values()]
}

export interface SessionSearch {
  readonly rows: readonly Found[]
  /** The server has not answered this query yet. */
  readonly pending: boolean
}

/** Search `profiles`' chats for `query` (blank: no search). */
export const useSessionSearch = (
  profiles: readonly string[],
  loaded: readonly Found[],
  query: string,
): SessionSearch => {
  const { backends } = useServices()
  const scope = profiles.join('\n')
  const search = useMemo(
    () =>
      createResource(async (q: string) => {
        const answers = await Promise.all(
          scope.split('\n').map(async profile => {
            const client = await backends.client(profile)
            const { hits } = await client.call('sessions.search', { query: q, limit: 50 })
            return hits.map(hit => ({ profile, session: hit.session }))
          }),
        )
        return answers.flat()
      }),
    [backends, scope],
  )
  const state = useStore(search.state)
  const q = query.trim()
  useEffect(() => {
    if (q === '') return undefined
    const timer = setTimeout(() => void search.load(q), DEBOUNCE_MS)
    return () => clearTimeout(timer)
  }, [search, q])
  const answered = state.status === 'ready' && state.scope === q ? state.value : null
  return { rows: q === '' ? [] : mergeSearch(loaded, q, answered), pending: q !== '' && answered === null }
}
