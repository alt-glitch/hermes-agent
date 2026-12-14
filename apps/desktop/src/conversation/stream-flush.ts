/**
 * The transcript as the thread draws it while a reply streams: main's adaptive delta flush
 * (use-message-stream/utils.ts STREAM_DELTA_FLUSH_MS / MAX_STREAM_FLUSH_GAP_MS). Every delta
 * re-parses the growing reply's Markdown, so drawing each one as it lands spends the main thread
 * on frames nobody can tell apart. While a turn runs the thread is redrawn at most every 40 ms,
 * stretched to three times what the last redraw cost and capped at 250 ms (text still moves four
 * times a second under load); anything that settles the turn draws at once.
 */

import type { ReadStore, Unsubscribe } from '../core/store'
import type { Transcript } from '../transcript/types'

export const STREAM_FLUSH_MS = 40
export const MAX_STREAM_FLUSH_GAP_MS = 250

export interface FlushedTranscript extends ReadStore<Transcript> {
  /** The thread finished drawing the last flush: how long that took sets the next gap. */
  readonly drawn: () => void
}

export const streamFlushed = (
  source: ReadStore<Transcript>,
  now: () => number = () => performance.now(),
): FlushedTranscript => {
  let shown = source.get()
  let timer: ReturnType<typeof setTimeout> | undefined
  let last = Number.NEGATIVE_INFINITY
  let cost = 0
  let flushedAt: number | null = null
  let stop: Unsubscribe | null = null
  const listeners = new Set<() => void>()
  const flush = () => {
    clearTimeout(timer)
    timer = undefined
    const next = source.get()
    if (next === shown) return
    shown = next
    last = now()
    flushedAt = last
    for (const listener of listeners) listener()
  }
  const changed = () => {
    if (source.get().turn === null) return flush()
    if (timer !== undefined) return
    const gap = Math.min(Math.max(STREAM_FLUSH_MS, cost * 3), MAX_STREAM_FLUSH_GAP_MS)
    timer = setTimeout(flush, Math.max(0, last + gap - now()))
  }
  return {
    get: () => shown,
    subscribe: listener => {
      if (listeners.size === 0) {
        shown = source.get()
        stop = source.subscribe(changed)
      }
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
        if (listeners.size > 0) return
        stop?.()
        stop = null
        clearTimeout(timer)
        timer = undefined
      }
    },
    drawn: () => {
      if (flushedAt === null) return
      cost = now() - flushedAt
      flushedAt = null
    },
  }
}
