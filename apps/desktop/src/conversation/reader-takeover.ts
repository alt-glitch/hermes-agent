/**
 * A reader who leaves the end of the thread without a wheel (a key, the scrollbar) lets go of the
 * follow before the scroll lands. use-stick-to-bottom (main's library) learns of an upward scroll
 * from the scroll event, 1 ms later, and drops it while a content resize is pending; the windowed
 * thread mounts and measures the turns a scroll brings into view, which resizes it in that frame,
 * so the follow would hold and the next resize take the reader back to the end. A wheel turn up
 * already lets go at once (the library's own wheel listener, as main's list.tsx onWheel).
 */

import { useEffect } from 'react'

/** Keys that scroll a page up (the browser's own handling), with Shift for Space. */
const upward = (event: KeyboardEvent): boolean =>
  event.key === 'PageUp' ||
  event.key === 'Home' ||
  event.key === 'ArrowUp' ||
  (event.key === ' ' && event.shiftKey)

const typing = (target: EventTarget | null): boolean =>
  target instanceof HTMLElement &&
  (target.isContentEditable || target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement)

export const useReaderTakeover = (scroller: HTMLElement | null, stopScroll: () => void): void => {
  useEffect(() => {
    if (!scroller) return undefined
    // The browser scrolls, for a key pressed with nothing focused, the scroller last pressed in.
    let pressedInside = false
    const onPointerDown = (event: PointerEvent): void => {
      pressedInside = event.target instanceof Node && scroller.contains(event.target)
      // A press on the scroller itself past its content box is a press on its scrollbar.
      if (event.target === scroller && event.offsetX >= scroller.clientWidth) stopScroll()
    }
    const onKeyDown = (event: KeyboardEvent): void => {
      if (!upward(event) || typing(event.target)) return
      const target = event.target
      const here =
        target instanceof Node && target !== document.body ? scroller.contains(target) : pressedInside
      if (here) stopScroll()
    }
    document.addEventListener('pointerdown', onPointerDown, true)
    document.addEventListener('keydown', onKeyDown, true)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown, true)
      document.removeEventListener('keydown', onKeyDown, true)
    }
  }, [scroller, stopScroll])
}
