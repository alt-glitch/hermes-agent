/** Search a single profile. Local rows appear immediately, then follow the server's ranking. */

import type { ConversationPage, Cursor, Session } from '@hermes/wire'
import { useEffect, useMemo } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { createStore } from '../core/store'
import { sessionTitle } from './title'
import { isMessaging } from './view'

const DEBOUNCE_MS = 200

/** A loaded row has fresher metadata than its search hit. IDs are unique within this profile. */
export const mergeSearch = (
  loaded: readonly Session[],
  query: string,
  hits: readonly Session[],
): Session[] => {
  const needle = query.trim().toLowerCase()
  if (!needle) return []
  const current = new Map(loaded.map(row => [row.id, row]))
  const out = new Map(hits.map(row => [row.id, current.get(row.id) ?? row]))
  for (const row of loaded) {
    const fields = [row.id, sessionTitle(row), row.preview, row.cwd ?? '', row.source]
    if (fields.some(value => value.toLowerCase().includes(needle))) out.set(row.id, row)
  }
  return [...out.values()]
}

interface PageState {
  readonly rows: readonly Session[]
  readonly next: Cursor | null
  readonly status: 'idle' | 'loading' | 'ready' | 'failed'
}

/** One query owns its cursor. A failed page leaves the earlier pages visible and can be retried. */
export const searchPages = (fetch: (after: Cursor | null) => Promise<ConversationPage>) => {
  const state = createStore<PageState>({ rows: [], next: null, status: 'idle' })
  const more = async (): Promise<void> => {
    const page = state.get()
    if (page.status === 'loading' || (page.status === 'ready' && page.next === null)) return
    state.set({ ...page, status: 'loading' })
    try {
      const { rows, next } = await fetch(page.next)
      state.set({ rows: [...page.rows, ...rows.map(hit => hit.session)], next, status: 'ready' })
    } catch {
      state.set({ ...page, status: 'failed' })
    }
  }
  return { state, more }
}

export const useSessionSearch = (profile: string, loaded: readonly Session[], query: string) => {
  const { backends, sessionView } = useServices()
  const { archived, hideMessaging } = useStore(sessionView)
  const text = query.trim()
  // Each profile and query has its own store. A late reply can only populate its old store.
  const pages = useMemo(
    () =>
      searchPages(async after => {
        const client = await backends.client(profile)
        return client.call('sessions.query', {
          text,
          after,
          limit: 50,
          filters: [
            { kind: 'archived', value: archived ? null : false },
            { kind: 'sources', names: [], exclude: true },
          ],
        })
      }),
    [backends, profile, text, archived],
  )
  const page = useStore(pages.state)
  useEffect(() => {
    if (!text) return undefined
    const timer = setTimeout(() => void pages.more(), DEBOUNCE_MS)
    return () => clearTimeout(timer)
  }, [pages, text])
  const rows = mergeSearch(loaded, text, page.rows)
  return {
    rows: hideMessaging ? rows.filter(row => !isMessaging(row)) : rows,
    loading: page.status === 'loading',
    failed: page.status === 'failed',
    more: page.next !== null || page.status === 'failed' ? pages.more : null,
  }
}
