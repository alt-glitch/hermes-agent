/**
 * Overlays opened with a key and driven from a search field (the palette, every cmdk picker): a
 * pointer that is merely present is not a pointer the user is using (`main`'s `keyboard-first.ts`).
 */

import { useEffect, useState } from 'react'

/**
 * True until the pointer moves or the wheel turns, from the moment the overlay mounts.
 *
 * A list that opens under a parked cursor, or re-flows under it as the query narrows, slides a row
 * beneath the pointer and the list takes that as a hover: Enter would then run the row the mouse
 * happened to sit on, not the one the user typed toward. Spread the result as
 * `pointer-events-none` on the list; one real movement hands hover back for the overlay's life.
 */
export const usePointerQuiet = (): boolean => {
  const [quiet, setQuiet] = useState(true)
  useEffect(() => {
    if (!quiet) return
    const wake = (): void => setQuiet(false)
    const options = { capture: true } as const
    globalThis.addEventListener('mousemove', wake, options)
    globalThis.addEventListener('wheel', wake, options)
    return () => {
      globalThis.removeEventListener('mousemove', wake, options)
      globalThis.removeEventListener('wheel', wake, options)
    }
  }, [quiet])
  return quiet
}
