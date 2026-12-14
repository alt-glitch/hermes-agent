/**
 * The setup chat's window size (`window.size`, `main`'s `hermes:window:size`): first-run onboarding
 * shows the chat in a smaller window and puts it back to a normal one when it ends.
 *
 * From `main`'s history: an intro replayed from Settings leaves an existing user's window where it
 * was (the bounds before onboarding come back, af4a05154e); bounds the app chose are not where the
 * user left the window, so they are not saved, or the app reopened as a 602 x 642 chat; a move or
 * resize by the user leaves them, and that placement is saved (117ce0b69c).
 */

import type { BrowserWindow, Rectangle } from 'electron'
import { sizedFor } from '../geometry.ts'

export type SizeMode = 'normal' | 'onboarding'

export class WindowSizing {
  /** The bounds each window had when onboarding sized it. */
  readonly #before = new WeakMap<BrowserWindow, Rectangle>()
  /** The bounds this module last gave each window. */
  readonly #given = new WeakMap<BrowserWindow, Rectangle>()

  size(window: BrowserWindow, mode: SizeMode, workAreaOf: (bounds: Rectangle) => Rectangle): void {
    const before = this.#before.get(window)
    this.#before.delete(window)
    if (window.isMaximized() || window.isFullScreen()) return
    const bounds = window.getBounds()
    if (mode === 'onboarding') this.#before.set(window, bounds)
    else if (before !== undefined) {
      // The user's own placement, not one the app chose: saved as usual.
      window.setBounds(before, true)
      return
    }
    const next = sizedFor(mode, bounds, workAreaOf(bounds))
    if (next === null) return
    this.#given.set(window, next)
    window.setBounds(next, true)
  }

  /** Still at the bounds the app gave it (within a pixel), so not a placement to remember. */
  appSized(window: BrowserWindow): boolean {
    const given = this.#given.get(window)
    if (given === undefined || window.isMaximized()) return false
    const bounds = window.getNormalBounds()
    return (['x', 'y', 'width', 'height'] as const).every(key => Math.abs(bounds[key] - given[key]) <= 1)
  }
}
