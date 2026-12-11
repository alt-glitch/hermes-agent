/**
 * What an overlay page (the HUD or the pet) may do to its own window: be dragged under the
 * cursor, be resized or placed, let clicks through, take the keyboard, frost its backdrop.
 *
 * The drag runs in main because only main sees the cursor in the units windows are placed in:
 * the grab offset is taken at `start`, and each `move` puts the window at cursor minus offset,
 * at the size it had at `start`, across displays of any scale.
 */

import { screen } from 'electron'
import type { BrowserWindow } from 'electron'
import type { Rect, WindowRole } from '@hermes/desktop-ipc'
import { HUD_MIN, PET_MIN, placedInside } from '../geometry.ts'
import { workAreas } from '../windows.ts'
import type { Translucency } from '@hermes/desktop-ipc'
import { hudFrost } from '../translucency.ts'

type OverlayRole = Extract<WindowRole, { kind: 'hud' } | { kind: 'pet' }>

export interface Surface {
  readonly clickThrough?: boolean
  readonly focusable?: boolean
  readonly frost?: boolean
}

/** The window is created non-resizable, which on Windows and Linux also blocks sizing by code. */
export function setBoundsResizing(window: BrowserWindow, bounds: Rect): void {
  const [width, height] = window.getSize()
  const unlock = (bounds.width !== width || bounds.height !== height) && !window.isResizable()
  if (unlock) window.setResizable(true)
  try {
    window.setBounds(bounds)
  } finally {
    if (unlock && !window.isDestroyed()) window.setResizable(false)
  }
}

/** Where the pet may be: wholly on a display, or centred on the main window's display. */
export function petPlace(requested: Rect, main: BrowserWindow | null): Rect {
  const home =
    main === null || main.isDestroyed() ? null : screen.getDisplayMatching(main.getContentBounds()).workArea
  return placedInside(requested, workAreas(), home, { width: PET_MIN, height: PET_MIN })
}

interface Drag {
  readonly dx: number
  readonly dy: number
  readonly width: number
  readonly height: number
}

export class Overlays {
  readonly #platform: NodeJS.Platform
  readonly #main: () => BrowserWindow | null
  // Keyed by window id; Electron never reuses one, so an entry left by a closed window is inert.
  readonly #drags = new Map<number, Drag>()
  readonly #frost = new Map<number, string | null>()
  readonly #translucency: () => Translucency

  constructor(platform: NodeJS.Platform, main: () => BrowserWindow | null, translucency: () => Translucency) {
    this.#platform = platform
    this.#main = main
    this.#translucency = translucency
  }

  move(window: BrowserWindow, role: OverlayRole, phase: 'start' | 'move' | 'end'): void {
    if (phase === 'end' || !this.#placeable(role)) {
      this.#drags.delete(window.id)
      return
    }
    const cursor = screen.getCursorScreenPoint()
    if (phase === 'start') {
      const b = window.getBounds()
      this.#drags.set(window.id, { dx: cursor.x - b.x, dy: cursor.y - b.y, width: b.width, height: b.height })
      return
    }
    const drag = this.#drags.get(window.id)
    if (drag === undefined) return
    // setBounds, not setPosition: Windows grows a transparent window a pixel per setPosition.
    window.setBounds({ x: cursor.x - drag.dx, y: cursor.y - drag.dy, width: drag.width, height: drag.height })
  }

  /** Resizes or places the window; answers where it really is now. */
  place(window: BrowserWindow, role: OverlayRole, requested: Rect): Rect {
    const next =
      role.kind === 'pet'
        ? petPlace(requested, this.#main())
        : {
            ...requested,
            width: Math.max(HUD_MIN.width, requested.width),
            height: Math.max(HUD_MIN.height, requested.height),
          }
    if (role.kind === 'pet' || this.#placeable(role)) setBoundsResizing(window, next)
    else setBoundsResizing(window, { ...window.getBounds(), width: next.width, height: next.height })
    return window.getBounds()
  }

  surface(window: BrowserWindow, role: OverlayRole, surface: Surface): void {
    if (surface.clickThrough !== undefined) {
      // Turning click-through on is refused where it could never be turned off again.
      const allowed = role.kind === 'hud' ? role.windowing.clickThrough : this.#platform !== 'linux'
      if (!surface.clickThrough || allowed)
        window.setIgnoreMouseEvents(surface.clickThrough, { forward: true })
    }
    if (surface.focusable !== undefined && role.kind === 'pet') {
      window.setFocusable(surface.focusable)
      if (surface.focusable) window.focus()
    }
    // macOS only: on Windows any backdrop material on a transparent window kills its transparency.
    if (surface.frost !== undefined && role.kind === 'hud' && this.#platform === 'darwin') {
      // The user's glass material while glass is on; none when it is off (a transparent window
      // has no page to hide a material behind). Re-issuing restarts its fade: only a change goes.
      const { vibrancy } = hudFrost(this.#translucency(), surface.frost)
      if (this.#frost.get(window.id) !== vibrancy) {
        this.#frost.set(window.id, vibrancy)
        window.setVibrancy(vibrancy)
      }
    }
  }

  #placeable(role: OverlayRole): boolean {
    return role.kind === 'pet' || role.windowing.drag === 'main'
  }
}
