/** A search hit points into the ordered history, possibly many pages back. Each read
 * must start at the preceding page, so the history remains continuous after the jump. */
import type { MessageId } from '@hermes/wire'
import { useEffect, useLayoutEffect } from 'react'
import type { StickToBottomInstance } from 'use-stick-to-bottom'
import { useChatTab } from '../app/chat-profile'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { historyBefore, type LiveSession } from '../session/live'

export const readToMessage = async (
  live: Pick<LiveSession, 'ready' | 'transcript' | 'older'>,
  message: MessageId,
  wanted: () => boolean,
) => {
  await live.ready
  const generation = live.transcript.get().generation
  while (wanted()) {
    const page = live.transcript.get()
    if (page.generation !== generation) return false
    if (page.stored.has(message)) return true
    const cursor = historyBefore(page)
    if (!cursor) return false
    // oxlint-disable-next-line no-await-in-loop -- one cursor per page
    await live.older()
    if (historyBefore(live.transcript.get()) === cursor) return false
  }
  return false
}

export const useSearchTarget = (live: LiveSession, scroll: StickToBottomInstance) => {
  const { t, toasts } = useServices()
  const { reveal } = useChatTab()
  const target = useStore(reveal)
  const found = useStore(live.transcript, page => target !== null && page.stored.has(target))
  const { scrollRef, contentRef, stopScroll } = scroll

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
    const frame = requestAnimationFrame(() => {
      if (reveal.get() !== target) return
      const viewport = scrollRef.current
      const row = contentRef.current?.querySelector<HTMLElement>(`[data-message-id="${CSS.escape(target)}"]`)
      if (viewport && row) {
        stopScroll()
        const bounds = row.getBoundingClientRect()
        const inset = Math.max(0, (viewport.clientHeight - bounds.height) / 2)
        viewport.scrollTop += bounds.top - viewport.getBoundingClientRect().top - inset
      }
      reveal.set(null)
    })
    return () => cancelAnimationFrame(frame)
  }, [target, found, reveal, scrollRef, contentRef, stopScroll])

  return { target, cancel: () => reveal.set(null) }
}
