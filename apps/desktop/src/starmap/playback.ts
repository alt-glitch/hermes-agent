/** The timeline's playback: its pacing, its Space hotkey, and the pointer gestures that reset the view. */

import { clamp } from './geometry'

/** A full play-through, reveal 0 → 1, in milliseconds. */
export const SWEEP_MS = 15000

/**
 * Smoothstep relaxed 45% toward linear: a soft start and end without the bare smoothstep's 1.5× rush
 * through the middle. Monotonic, so `unease` can invert it.
 */
export const ease = (t: number): number => {
  const u = clamp(t, 0, 1)
  return 0.45 * u + 0.55 * (u * u * (3 - 2 * u))
}

/** The clock progress at which `ease` reaches `y` (bisection), so a resume continues where it stood. */
export const unease = (y: number): number => {
  let lo = 0
  let hi = 1
  for (let i = 0; i < 24; i += 1) {
    const mid = (lo + hi) / 2
    if (ease(mid) < y) lo = mid
    else hi = mid
  }
  return (lo + hi) / 2
}

/** What `ignoresSpace` reads of an element. */
export type Focused = Pick<HTMLElement, 'closest' | 'isContentEditable' | 'tagName'>

/**
 * Whether a window keydown must leave playback alone: not Space, already handled, typed into a field
 * or pressed on a control that takes Space itself, or inside a menu (menu items are `div`s; Space on
 * one must not also toggle playback, main fedaad0cc4).
 */
export const ignoresSpace = (
  event: Pick<KeyboardEvent, 'code' | 'defaultPrevented' | 'key'> & {
    readonly target: Pick<Element, 'closest'> | null
  },
  active: Focused | null,
): boolean => {
  if (event.code !== 'Space' && event.key !== ' ') return true
  if (event.defaultPrevented) return true
  if (
    active !== null &&
    (['INPUT', 'TEXTAREA', 'BUTTON'].includes(active.tagName) || active.isContentEditable)
  )
    return true
  return (active?.closest('[role=menu]') ?? event.target?.closest('[role=menu]') ?? null) !== null
}

/** macOS smart zoom (two-finger double tap): a ctrl wheel with no movement. */
export const isSmartZoom = (event: Pick<WheelEvent, 'ctrlKey' | 'deltaX' | 'deltaY'>): boolean =>
  event.ctrlKey && event.deltaX === 0 && event.deltaY === 0

/** True on the second of two taps within 300 ms (a trackpad tap may never send `dblclick`). */
export const doubleTaps = (): ((now: number) => boolean) => {
  let last = -Infinity
  return now => {
    if (now - last < 300) {
      last = -Infinity
      return true
    }
    last = now
    return false
  }
}
