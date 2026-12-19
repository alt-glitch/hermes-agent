/**
 * PageUp and PageDown page the focused chat by one viewport, wherever the keyboard is (main's
 * `conversation.scrollPageUp/Down`, 2d047b6bf9). The browser's own paging scrolls whichever box
 * holds the focus, which in the panes is rarely the thread; the command layer asks the focused
 * tab instead (`ChatTab.page`), and only that tab's thread moves, so the other chat of a split
 * stays where its reader left it.
 */

import { useEffect, useEffectEvent } from 'react'

import type { ReadStore } from '../core/store'

export type PageDirection = -1 | 1

/** One press. A new object per press, so the same direction twice is two pages. */
export interface PageRequest {
  readonly direction: PageDirection
}

/** Within this many pixels of the end the reader is at the end (main's THREAD_SCROLL_STICKY_THRESHOLD_PX). */
const AT_END_PX = 8

/**
 * Move `scroller` one viewport per request of `page`. `stopScroll` lets go of the follow first;
 * `readOlder` takes a press the clamped top would swallow (it answers whether it did).
 */
export const useThreadPaging = (
  page: ReadStore<PageRequest | null>,
  scroller: HTMLElement | null,
  stopScroll: () => void,
  readOlder: (direction: PageDirection) => boolean,
): void => {
  const turn = useEffectEvent((element: HTMLElement, direction: PageDirection) => {
    const fromEnd = element.scrollHeight - element.scrollTop - element.clientHeight
    // At the end a PageDown changes nothing and must keep the follow: the browser clamps the
    // write and sends no scroll event that would take hold again.
    if (direction > 0 && fromEnd <= AT_END_PX) return
    stopScroll()
    // At the top the write is clamped too: the page before is read, as an upward wheel turn does.
    if (readOlder(direction)) return
    element.scrollTop += direction * element.clientHeight
  })
  useEffect(() => {
    if (!scroller) return undefined
    return page.subscribe(() => {
      const request = page.get()
      if (request !== null) turn(scroller, request.direction)
    })
  }, [page, scroller])
}
