/** Profile-local chat pages. New activity reloads the window the user has already opened.
 * An older page finishing after a refresh cannot put a removed chat back into the list. */

import type { Cursor, Session, SessionPage } from '@hermes/wire'
import type { Backends } from '../app/backends'
import type { ResourceState } from '../core/latest'
import { cursorPages } from '../core/cursor-pages'
import { createStore } from '../core/store'

type Page<Row extends Session> = Pick<SessionPage, 'next'> & { readonly sessions: readonly Row[] }

export const sessionPages = <Row extends Session>(
  profile: string,
  fetch: (before: Cursor | null) => Promise<Page<Row>>,
) => {
  const state = createStore<ResourceState<Page<Row>>>({ status: 'idle', scope: profile, value: null })
  let depth = 0
  let visited = new Set<Cursor>()
  let generation = 0
  let retryAppend = false
  const read = async (append: boolean): Promise<void> => {
    const previous = state.get()
    const before = previous.value?.next ?? null
    if (append && (!before || previous.status === 'loading')) return
    const mine = ++generation
    retryAppend = append
    state.set({ status: 'loading', scope: profile, value: previous.value })
    const rows = new Map(append ? previous.value?.sessions.map(row => [row.id, row]) : [])
    let next = append ? before : null
    let count = append ? depth : 0
    const wanted = append ? depth + 1 : Math.max(1, depth)
    const seen = new Set(append ? visited : undefined)
    try {
      for await (const page of cursorPages(fetch, row => row.next, { before: next, visited: seen })) {
        if (mine !== generation) return
        for (const row of page.sessions) rows.set(row.id, row)
        next = page.next
        count++
        if (count >= wanted) break
      }
      if (mine !== generation) return
      visited = seen
      depth = count
      state.set({ status: 'ready', scope: profile, value: { sessions: [...rows.values()], next } })
    } catch (error) {
      if (mine === generation) state.set({ status: 'failed', scope: profile, value: previous.value, error })
    }
  }
  return {
    state,
    load: (_profile: string) => read(false),
    more: () => read(true),
    retry: () => read(retryAppend),
  }
}

export type SessionPages = ReturnType<typeof sessionPages>

export const sessionLists = (backends: Backends, archived: boolean) => {
  const lists = new Map<string, SessionPages>()
  const resource = (profile: string): SessionPages => {
    let list = lists.get(profile)
    if (!list) {
      list = sessionPages(profile, async before =>
        (await backends.client()).call('sessions.list', { profile, before, archived }),
      )
      lists.set(profile, list)
      if (!archived) void list.load(profile)
    }
    return list
  }
  return Object.assign(resource, {
    loaded: () => lists.entries(),
    retire: (profile: string) => lists.delete(profile),
  })
}
