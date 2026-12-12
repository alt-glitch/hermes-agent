/** One active profile's view of the scheduler's results. The server owns the read watermark. */

import type { InboxItem, InboxPage, SessionId, WireClient } from '@hermes/wire'

import { createResource, type ResourceState } from '../core/latest'
import type { ReadStore } from '../core/store'

export interface Inbox {
  readonly profile: string
  readonly state: ReadStore<ResourceState<InboxPage>>
  refresh(): Promise<void>
  markRead(session: SessionId): Promise<void>
  watch(): () => void
}

interface InboxSource {
  list(): Promise<InboxPage>
  read(session: SessionId): Promise<unknown>
  follow(onChange: () => void, onReset: () => void): Promise<() => void>
}

export const inboxSource = (client: () => Promise<WireClient>): InboxSource => ({
  list: async () => (await client()).call('inbox.list', { limit: 200 }),
  read: async session => (await client()).call('inbox.read', { session }),
  follow: async (change, reset) =>
    (await client()).follow(null, event => {
      if (event.kind === 'sessions.changed') change()
      if (event.kind === 'reset') reset()
    }),
})

const paint = (page: InboxPage, session: SessionId, unread: boolean): InboxPage => {
  const item = page.items.find(row => row.session === session)
  if (!item || item.unread === unread) return page
  return {
    items: page.items.map(row => (row === item ? { ...row, unread } : row)),
    unread_count: Math.max(0, page.unread_count + (unread ? 1 : -1)),
  }
}

export const createInbox = (
  profile: string,
  source: InboxSource,
  announce: (items: readonly InboxItem[]) => void,
): Inbox => {
  const pending = new Set<SessionId>()
  const results = createResource(async () => {
    let page = await source.list()
    for (const session of pending) page = paint(page, session, false)
    return page
  })
  const refresh = () => results.load(profile)

  const markRead = async (session: SessionId) => {
    const current = results.state.get().value
    if (!current?.items.some(item => item.session === session && item.unread) || pending.has(session)) return
    pending.add(session)
    results.push(profile, paint(current, session, false))
    try {
      await source.read(session)
    } catch (error) {
      const latest = results.state.get().value
      if (latest) results.push(profile, paint(latest, session, true))
      throw error
    } finally {
      // A list issued during this write may still hold the old watermark. Supersede it.
      pending.delete(session)
      void refresh()
    }
  }

  const watch = () => {
    let settled: Set<SessionId> | null = null
    let timer: ReturnType<typeof setTimeout> | undefined
    let disposed = false
    const unsubscribe = results.state.subscribe(() => {
      const state = results.state.get()
      if (state.status !== 'ready') return
      const finished = state.value.items.filter(item => !item.running)
      const fresh = finished.filter(item => item.unread && settled !== null && !settled.has(item.session))
      settled ??= new Set()
      for (const item of finished) settled.add(item.session)
      if (fresh.length) announce(fresh)
    })
    const changed = () => {
      if (disposed || timer !== undefined) return
      timer = setTimeout(() => {
        timer = undefined
        void refresh()
      }, 1500)
    }
    const reset = () => {
      if (disposed) return
      settled = null
      void refresh()
    }
    // An older or separate scheduler process can write state.db without emitting a wire event.
    const poll = setInterval(() => void refresh(), 60_000)
    const stop = source.follow(changed, reset).catch(() => undefined)
    void refresh()
    return () => {
      disposed = true
      unsubscribe()
      clearTimeout(timer)
      clearInterval(poll)
      void stop.then(unfollow => unfollow?.())
    }
  }

  return { profile, state: results.state, refresh, markRead, watch }
}
