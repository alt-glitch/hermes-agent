/** A source on one backend. Advance across skipped logs too, and keep the last page on failure. */

import type { Cursor, ForeignPage, ForeignSession } from '@hermes/wire'
import { createStore } from '../core/store'

interface Listing {
  readonly rows: readonly ForeignSession[]
  readonly next: Cursor | null
  readonly host: string | null
  readonly unreadable: number
  readonly status: 'idle' | 'loading' | 'ready' | 'failed'
}

const EMPTY: Listing = { rows: [], next: null, host: null, unreadable: 0, status: 'idle' }

export const createLogList = (get: (after: Cursor | null) => Promise<ForeignPage>) => {
  const state = createStore(EMPTY)
  let depth = 1
  const load = async (refresh = false): Promise<void> => {
    const current = state.get()
    if (current.status === 'loading') return
    state.set({ ...current, status: 'loading' })
    const start = refresh ? EMPTY : current
    const rows = new Map(start.rows.map(row => [row.handle, row]))
    let { next, unreadable, host } = start
    let pages = 0
    const count = refresh ? depth : 1
    try {
      do {
        // Each page gives the cursor for the next.
        // oxlint-disable-next-line no-await-in-loop
        const page = await get(next)
        for (const row of page.sessions) rows.set(row.handle, row)
        next = page.next
        host = page.host
        unreadable += page.unreadable
        pages++
      } while (next && pages < count)
      depth = !refresh && current.next ? depth + 1 : pages
      state.set({ rows: [...rows.values()], next, unreadable, host, status: 'ready' })
    } catch {
      state.set({ ...current, status: 'failed' })
    }
  }
  return { state, load }
}
