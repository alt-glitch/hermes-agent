/** Search a single profile. Local rows appear immediately, then follow the server's ranking. */

import type { ConversationPage, Cursor, Session } from '@hermes/wire'
import { useEffect, useMemo } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { derive, NONE } from '../core/store'
import { sessionPages } from './pages'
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

/** One query owns its cursor. Use the same retry and refresh semantics as the full list. */
export const searchPages = (fetch: (after: Cursor | null) => Promise<ConversationPage>, profile = '') => {
  const pages = sessionPages(profile, async after => {
    const { rows, next } = await fetch(after)
    return { sessions: rows.map(hit => hit.session), next }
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

export const useSessionSearch = (profile: string, loaded: readonly Session[], query: string) => {
  const { backends, sessionView, sessions } = useServices()
  const { archived, hideMessaging } = useStore(sessionView)
  const text = query.trim()
  // A row removed or archived from search must disappear even when the original hit was
  // outside the loaded window. Refresh on committed list replacements, never on each render.
  const revision = useStore(sessions(profile).state, state => (text ? state.value : null))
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
      }, profile),
    [backends, profile, text, archived],
  )
  const page = useStore(pages.state)
  useEffect(() => {
    if (!text) return undefined
    const timer = setTimeout(() => void pages.refresh(), DEBOUNCE_MS)
    return () => clearTimeout(timer)
  }, [pages, text, revision])
  const rows = mergeSearch(loaded, text, page.rows)
  return {
    rows: hideMessaging ? rows.filter(row => !isMessaging(row)) : rows,
    loading: page.status === 'loading',
    failed: page.status === 'failed',
    more: page.next !== null || page.status === 'failed' ? pages.more : null,
  }
}
