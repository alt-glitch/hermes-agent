/** A search hit points into the ordered history, possibly many pages back. Each read
 * must start at the preceding page, so the history remains continuous after the jump. */
import type { MessageId } from '@hermes/wire'
import { useEffect, useLayoutEffect } from 'react'
import type { StickToBottomInstance } from 'use-stick-to-bottom'
import { useChatTab } from '../app/chat-profile'
import { useServices } from '../app/services'
import { cursorPages } from '../core/cursor-pages'
import { useStore } from '../core/react'
import { historyBefore, type LiveSession } from '../session/live'
import { isPlaced } from '../transcript/order'
import type { Transcript } from '../transcript/types'
import type { ThreadWindow } from './thread-window'

// A disjoint page can add message content to the cache before its position is known.
const located = (page: Transcript, id: MessageId) => page.stored.has(id) && isPlaced(page.runs, id)

export const readToMessage = async (
  live: Pick<LiveSession, 'ready' | 'transcript' | 'older'>,
  message: MessageId,
  wanted: () => boolean,
) => {
  await live.ready
  const first = live.transcript.get()
  const active = (page: Transcript) => wanted() && page.generation === first.generation
  if (!active(first)) return false
  if (located(first, message)) return true
  const before = historyBefore(first)
  if (!before) return false
  const read = async (cursor: MessageId | null) => {
    const page = live.transcript.get()
    if (active(page) && historyBefore(page) === cursor) await live.older()
    const result = live.transcript.get()
    const found = located(result, message)
    const previous = active(result) && !found ? historyBefore(result) : null
    return { found, next: previous === cursor ? null : previous }
  }
  for await (const { found } of cursorPages(read, page => page.next, { before })) {
    const current = live.transcript.get()
    if (!active(current)) return false
    if (found) return located(current, message)
  }
  return false
}

export const useSearchTarget = (live: LiveSession, scroll: StickToBottomInstance, thread: ThreadWindow) => {
  const { t, toasts } = useServices()
  const { reveal } = useChatTab()
  const target = useStore(reveal)
  const found = useStore(live.transcript, page => target !== null && located(page, target))
  const { scrollRef, stopScroll } = scroll

  useEffect(() => {
    if (!target || found) return
    let mounted = true
    const wanted = () => mounted && reveal.get() === target
    const failed = (message: string) => {
      if (!wanted()) return
      reveal.set(null)
      toasts.show({ kind: 'error', message })
    }
    void readToMessage(live, target, wanted).then(
      reached => reached || failed(t.t('commandCenter.noResults')),
      error => failed(error instanceof Error ? error.message : String(error)),
    )
    return () => {
      mounted = false
    }
  }, [live, target, found, reveal, t, toasts])

  useLayoutEffect(() => {
    if (!target || !found) return
    // Wait for a folded response to expose the selected step, and the scroll host
    // to account for the newly prepended content. Only move this tab's viewport.
    // The thread is windowed: a hit far from the viewport is scrolled to by its turn first, and
    // placed exactly once that turn is drawn (a few frames at most).
    let tries = 0
    let frame = 0
    const place = () => {
      if (reveal.get() !== target) return
      const viewport = scrollRef.current
      stopScroll()
      const row = thread.locate(target)
      if (row === null && tries++ < 30) {
        frame = requestAnimationFrame(place)
        return
      }
      if (viewport && row) {
        const bounds = row.getBoundingClientRect()
        const inset = Math.max(0, (viewport.clientHeight - bounds.height) / 2)
        viewport.scrollTop += bounds.top - viewport.getBoundingClientRect().top - inset
      }
      reveal.set(null)
    }
    frame = requestAnimationFrame(place)
    return () => cancelAnimationFrame(frame)
  }, [target, found, reveal, scrollRef, stopScroll, thread])

  return { target, cancel: () => reveal.set(null) }
}
