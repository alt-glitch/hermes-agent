/**
 * The HUD: a floating chat bar over other apps, showing one session with its own backend
 * connection. Entering it hides the main window; leaving it brings the main window back and
 * hands the session over (`hud.changed` carries the session the HUD was on, because the backend
 * streams a turn to one socket only and the main window must resume it).
 *
 *   closed --open--> open --close / Cmd+W / closed by itself--> closing --closed--> closed
 *
 * `open` on another profile respawns the window (a renderer adopts its backend once, at boot);
 * the old window is then superseded and its `closed` changes nothing. While the HUD is open the
 * global chord Cmd/Ctrl+Shift+G parks it under the cursor. Where the user leaves it is kept in
 * `hud-state.json`.
 */

import { screen } from 'electron'
import type { BrowserWindow } from 'electron'
import type { HudState, HudWindowing, ProfileId } from '@hermes/desktop-ipc'
import { cursorInWindow, hudDefault, restoredOverlay, snapOrigin } from '../geometry.ts'
import type { Rect } from '../geometry.ts'
import type { JsonFile } from '../json-file.ts'
import type { Logger } from '../log.ts'
import type { Windows } from '../windows.ts'
import { focusWindow, workAreas } from '../windows.ts'
import { HUD_SNAP_CHORD } from './chords.ts'
import type { GlobalChords } from './chords.ts'
import { setBoundsResizing } from './overlays.ts'

export interface HudDeps {
  readonly windows: Windows
  readonly saved: JsonFile<Rect | null>
  readonly chords: GlobalChords
  readonly windowing: HudWindowing
  readonly log: Logger
}

interface Live {
  readonly window: BrowserWindow
  sessionId: string | null
  readonly profile: ProfileId | null
  /** Whether leaving brings the main window back: armed when one existed at open, shown or not. */
  readonly restoreMain: boolean
}

type Hud = { readonly state: 'closed' } | ({ readonly state: 'open' | 'closing' } & Live)

const CURSOR_POLL_MS = 60
/** The point of the bar that lands under the cursor on a snap: the composer's centre. */
const SNAP_ANCHOR_Y = 48

/** Linux on native Wayland: the Ozone backend Electron picks (a flag, the hint, else the session). */
export function linuxWayland(
  platform: NodeJS.Platform,
  env: Readonly<Record<string, string | undefined>>,
  argv: readonly string[],
): boolean {
  if (platform !== 'linux') return false
  const flag = (name: string): string | undefined =>
    argv
      .find(arg => arg.startsWith(`--${name}=`))
      ?.slice(name.length + 3)
      .toLowerCase()
  const requested =
    flag('ozone-platform') ??
    flag('ozone-platform-hint') ??
    env['ELECTRON_OZONE_PLATFORM_HINT']?.toLowerCase()
  return (
    requested === 'wayland' ||
    (requested !== 'x11' &&
      (env['XDG_SESSION_TYPE'] === 'wayland' ||
        (env['WAYLAND_DISPLAY'] !== undefined && env['DISPLAY'] === undefined)))
  )
}

/** What the window system lets the HUD do, from the platform and the Ozone backend Electron picks. */
export function hudWindowing(
  platform: NodeJS.Platform,
  env: Readonly<Record<string, string | undefined>>,
  argv: readonly string[],
): HudWindowing {
  if (platform !== 'linux') return { clickThrough: true, drag: 'main', cursorFeed: false }
  const wayland = linuxWayland(platform, env, argv)
  // X11 cannot take click-through back, so the HUD stays solid there; Wayland owns window moves.
  return wayland
    ? { clickThrough: true, drag: 'native', cursorFeed: true }
    : { clickThrough: false, drag: 'main', cursorFeed: false }
}

export class HudController {
  readonly #deps: HudDeps
  #hud: Hud = { state: 'closed' }

  constructor(deps: HudDeps) {
    this.#deps = deps
  }

  get windowing(): HudWindowing {
    return this.#deps.windowing
  }

  get state(): HudState {
    return {
      open: this.#hud.state === 'open',
      sessionId: this.#hud.state === 'closed' ? null : this.#hud.sessionId,
      ...(this.#hud.state !== 'closed' && this.#hud.profile !== null ? { profile: this.#hud.profile } : {}),
    }
  }

  /** The live HUD window, when `windowId` is it. */
  windowFor(windowId: number): BrowserWindow | null {
    return this.#hud.state === 'open' && this.#hud.window.id === windowId ? this.#hud.window : null
  }

  open(sessionId: string | null, profile: ProfileId | null): HudState {
    const hud = this.#hud
    if (hud.state === 'open' && profile !== null && profile !== hud.profile) {
      if (this.#deps.windows.protectEdits(hud.window.id)) return this.state
      this.#spawn(sessionId, profile, hud.restoreMain)
      hud.window.destroy()
    } else if (hud.state === 'open') {
      // Asked from another chat: put that chat in the HUD rather than only raising it.
      if (sessionId !== null && sessionId !== hud.sessionId) {
        hud.sessionId = sessionId
        this.#deps.windows.pushTo(hud.window.id, 'hud.goto', sessionId)
        this.#announce()
      }
      focusWindow(hud.window)
      return this.state
    } else {
      const main = this.#deps.windows.main
      const restoreMain = hud.state === 'closing' ? hud.restoreMain : main !== null && !main.isDestroyed()
      this.#spawn(sessionId, profile, restoreMain)
    }
    if (!this.#deps.chords.claim('hud-snap', HUD_SNAP_CHORD, () => this.snap())) {
      this.#deps.log.warn('hud', `${HUD_SNAP_CHORD} is taken by another app; snap is unavailable`)
    }
    this.#announce()
    return this.state
  }

  /** Leaves HUD mode. With no live window it still releases what an open HUD holds. */
  close(): void {
    const hud = this.#hud
    if (hud.state === 'open') {
      if (this.#deps.windows.protectEdits(hud.window.id)) return
      this.#hud = { ...hud, state: 'closing' }
      this.#deps.windows.closeGracefully(hud.window)
    } else if (hud.state === 'closed') {
      this.#deps.chords.release('hud-snap')
      this.#announce()
    }
  }

  /** The HUD reports the session it is on, so leaving can hand it to the main window. */
  session(windowId: number, sessionId: string | null): void {
    if (this.#hud.state === 'open' && this.#hud.window.id === windowId) this.#hud.sessionId = sessionId
  }

  /** Back to the default size and place on the display under the cursor. */
  reset(windowId: number): boolean {
    const window = this.windowFor(windowId)
    if (window === null) return false
    const area = screen.getDisplayNearestPoint(screen.getCursorScreenPoint()).workArea
    setBoundsResizing(window, hudDefault(area))
    this.#persist(window)
    return true
  }

  /** Parks the bar's composer under the cursor (the global chord). */
  snap(): void {
    if (this.#hud.state !== 'open' || this.#deps.windowing.drag !== 'main') return
    const window = this.#hud.window
    const cursor = screen.getCursorScreenPoint()
    const bounds = window.getBounds()
    const origin = snapOrigin(
      cursor,
      { x: Math.round(bounds.width / 2), y: SNAP_ANCHOR_Y },
      bounds,
      window.webContents.getZoomFactor(),
      screen.getDisplayNearestPoint(cursor).workArea,
    )
    // setBounds, not setPosition: Windows grows a transparent window a pixel per setPosition.
    window.setBounds({ ...origin, width: bounds.width, height: bounds.height })
  }

  #spawn(sessionId: string | null, profile: ProfileId | null, restoreMain: boolean): void {
    const { windows, windowing } = this.#deps
    const area = screen.getDisplayNearestPoint(screen.getCursorScreenPoint()).workArea
    const saved = this.#deps.saved.get()
    const fallback = hudDefault(area)
    const bounds = saved === null ? fallback : restoredOverlay(saved, workAreas(), fallback)
    const window = windows.open({ kind: 'hud', sessionId, profile, windowing }, bounds, () => {
      // The HUD is the surface now: step the app window aside.
      if (restoreMain && this.#hud.state === 'open' && this.#hud.window === window) windows.main?.hide()
    })
    this.#hud = { state: 'open', window, sessionId, profile, restoreMain }
    let timer: ReturnType<typeof setTimeout> | undefined
    const persist = (): void => {
      clearTimeout(timer)
      timer = setTimeout(() => this.#persist(window), 250)
    }
    window.on('move', persist)
    window.on('resize', persist)
    const stopFeed = windowing.cursorFeed ? this.#feedCursor(window) : () => {}
    window.on('closed', () => {
      clearTimeout(timer)
      stopFeed()
      this.#closed(window)
    })
  }

  /** The one teardown, however the window went: release the chord, bring the app back, tell every window. */
  #closed(window: BrowserWindow): void {
    const hud = this.#hud
    if (hud.state === 'closed' || hud.window !== window) return
    this.#hud = { state: 'closed' }
    this.#deps.chords.release('hud-snap')
    const { windows } = this.#deps
    if (windows.closing) return
    if (hud.restoreMain) windows.showMain()
    windows.broadcast('hud.changed', {
      open: false,
      sessionId: hud.sessionId,
      ...(hud.profile !== null ? { profile: hud.profile } : {}),
    })
  }

  #announce(): void {
    this.#deps.windows.broadcast('hud.changed', this.state)
  }

  #persist(window: BrowserWindow): void {
    if (window.isDestroyed()) return
    const { x, y, width, height } = window.getNormalBounds()
    void this.#deps.saved
      .update(() => ({ x, y, width, height }))
      .catch(error => this.#deps.log.warn('hud', 'HUD place not saved', { error: String(error) }))
  }

  /**
   * Where click-through cannot forward mouse moves, the page never hears the cursor come back
   * to the bar; main can see it, so it says where it is (only when that changes).
   */
  #feedCursor(window: BrowserWindow): () => void {
    let last = ''
    const timer = setInterval(() => {
      if (window.isDestroyed() || !window.isVisible()) return
      const point = cursorInWindow(
        screen.getCursorScreenPoint(),
        window.getBounds(),
        window.webContents.getZoomFactor(),
      )
      const key = point === null ? 'out' : `${Math.round(point.x)},${Math.round(point.y)}`
      if (key === last) return
      last = key
      this.#deps.windows.pushTo(window.id, 'hud.cursor', point)
    }, CURSOR_POLL_MS)
    return () => clearInterval(timer)
  }
}
