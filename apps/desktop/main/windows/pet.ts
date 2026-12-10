/**
 * The popped-out pet: one transparent, non-activating window above other apps that shows only
 * the pet, so it stays in view while Hermes is minimized. The main window publishes the pet's
 * state (`window.publish`); the pet asks things of the main window (`pet.request`).
 *
 * The pet always lands wholly on a display. When its window goes away by itself (Cmd+W), the
 * main window hears `pop-in` so the pet comes back inside it; never during a quit, because the
 * renderer would then save "not popped out" and the next launch would lose the pet's place.
 */

import type { BrowserWindow } from 'electron'
import type { PetRequest, Rect } from '@hermes/desktop-ipc'
import type { Windows } from '../windows.ts'
import { focusWindow } from '../windows.ts'
import { petPlace, setBoundsResizing } from './overlays.ts'

export class PetOverlay {
  readonly #windows: Windows
  #window: BrowserWindow | null = null

  constructor(windows: Windows) {
    this.#windows = windows
  }

  /** `screen: false` bounds are in the main window's page; answers the screen bounds it opened at. */
  open(bounds: Rect, onScreen: boolean): Rect {
    const main = this.#windows.main
    const content = !onScreen && main !== null && !main.isDestroyed() ? main.getContentBounds() : null
    const requested =
      content === null ? bounds : { ...bounds, x: content.x + bounds.x, y: content.y + bounds.y }
    const placed = petPlace(requested, main)
    const live = this.#window
    if (live !== null && !live.isDestroyed()) {
      setBoundsResizing(live, placed)
      live.showInactive()
      return placed
    }
    const window = this.#windows.open({ kind: 'pet' }, placed)
    this.#window = window
    window.on('closed', () => {
      if (this.#window !== window) return
      this.#window = null
      const home = this.#windows.main
      if (!this.#windows.closing && home !== null)
        this.#windows.pushTo(home.id, 'pet.requested', { type: 'pop-in' })
    })
    return placed
  }

  /**
   * The main window took the pet back: the window goes at once (a close the page could stall
   * would leave a transparent click trap), and no `pop-in` echoes to the window that asked.
   */
  close(): void {
    const window = this.#window
    this.#window = null
    if (window !== null && !window.isDestroyed()) window.destroy()
  }

  /** From the pet window only. Showing or hiding the app is main's; the rest goes to the main window. */
  request(windowId: number, request: PetRequest): void {
    if (this.#window?.id !== windowId) throw new Error('Only the pet window asks this.')
    const main = this.#windows.main
    if (main === null || main.isDestroyed()) return
    if (request.type === 'toggle-app') {
      if (main.isMinimized() || !main.isVisible()) focusWindow(main)
      else main.minimize()
      return
    }
    if (request.type === 'open-app') focusWindow(main)
    // The renderer saves where the pet is: give it the on-screen spot, not the raw ask.
    const forwarded =
      request.type === 'bounds' && request.bounds !== undefined
        ? { ...request, bounds: petPlace(request.bounds, main) }
        : request
    this.#windows.pushTo(main.id, 'pet.requested', forwarded)
  }
}
