/**
 * Keeping a window at the persisted UI scale (`settings.zoomLevel`), as `main`'s zoom.ts.
 *
 * Chromium drops a window's zoom more often than it is asked to:
 * - it keeps zoom per URL, and a hash route is a URL of its own, so an in-page navigation (this
 *   app routes by the location hash) applies that route's record, 100% for one never zoomed
 *   (main #48658, #38854, #79863);
 * - a resize, a minimize and restore, a move onto a monitor with another scale, or a focus change
 *   (alt-tab on a Windows high-DPI display, #50837) can reset it (main 036b659527).
 * So the level is put back after every such event, only when the window drifted from it: blind
 * re-applying during a Wayland resize storm races the compositor (#84818). Linux reports only the
 * noisy `resize`/`move` (and `focus` on every in-app focus shift), so those wait 100 ms for quiet;
 * and since a re-apply can land before the compositor commits the new scale, Linux checks again
 * up to three times, 300 ms apart.
 */

export const RESIZE_DELAY_MS = 100
export const SETTLE_DELAY_MS = 300
export const MAX_SETTLE_CHECKS = 3

export type ZoomWindowEvent =
  | 'show'
  | 'restore'
  | 'focus'
  | 'maximize'
  | 'unmaximize'
  | 'resize'
  | 'move'
  | 'resized'
  | 'moved'

/** The window events after which the level is put back, per platform (main zoomReassertWindowEvents). */
export function reassertEvents(platform: NodeJS.Platform): readonly ZoomWindowEvent[] {
  if (platform === 'linux') return ['show', 'restore', 'focus', 'resize', 'move']
  if (platform === 'win32') return ['show', 'restore', 'focus', 'maximize', 'unmaximize', 'resized', 'moved']
  return ['show', 'restore', 'focus', 'resized', 'moved']
}

/** Waits for quiet first: `resize` and `move` everywhere, `focus` on Linux (intra-app focus shifts). */
export const debounced = (event: ZoomWindowEvent, platform: NodeJS.Platform): boolean =>
  event === 'resize' || event === 'move' || (platform === 'linux' && event === 'focus')

export interface ZoomedContents {
  isDestroyed(): boolean
  getZoomLevel(): number
  setZoomLevel(level: number): void
  on(
    event: 'did-navigate-in-page',
    listener: (event: unknown, url: string, isMainFrame: boolean) => void,
  ): void
}

export interface ZoomedWindow {
  isDestroyed(): boolean
  on(event: ZoomWindowEvent | 'closed', listener: () => void): void
  readonly webContents: ZoomedContents
}

export interface ZoomTimers {
  setTimeout(run: () => void, ms: number): () => void
}

const realTimers: ZoomTimers = {
  setTimeout: (run, ms) => {
    const handle = setTimeout(run, ms)
    return () => clearTimeout(handle)
  },
}

/** Puts `level` back on `contents` when it shows another; true when it had drifted. */
export function reassert(contents: ZoomedContents, level: number): boolean {
  if (contents.isDestroyed() || Math.abs(contents.getZoomLevel() - level) < 1e-9) return false
  contents.setZoomLevel(level)
  return true
}

/** Keeps `window` at `level()` across its window events and its main frame's in-page navigations. */
export function keepZoom(
  window: ZoomedWindow,
  level: () => number,
  platform: NodeJS.Platform,
  timers: ZoomTimers = realTimers,
): void {
  let cancelQuiet: (() => void) | null = null
  let cancelSettle: (() => void) | null = null
  let settleChecks = 0
  const alive = (): boolean => !window.isDestroyed() && !window.webContents.isDestroyed()
  const settle = (): void => {
    if (platform !== 'linux' || ++settleChecks > MAX_SETTLE_CHECKS) return
    cancelSettle = timers.setTimeout(() => {
      if (!alive()) return
      reassert(window.webContents, level())
      settle()
    }, SETTLE_DELAY_MS)
  }
  const now = (): void => {
    cancelSettle?.()
    settleChecks = 0
    reassert(window.webContents, level())
    settle()
  }
  for (const event of reassertEvents(platform)) {
    window.on(event, () => {
      if (!alive()) return
      if (!debounced(event, platform)) return now()
      cancelQuiet?.()
      cancelQuiet = timers.setTimeout(() => {
        if (alive()) now()
      }, RESIZE_DELAY_MS)
    })
  }
  window.webContents.on('did-navigate-in-page', (_event, _url, isMainFrame) => {
    // A subframe's hash change is not the window's scale.
    if (isMainFrame && alive()) reassert(window.webContents, level())
  })
  window.on('closed', () => {
    cancelQuiet?.()
    cancelSettle?.()
  })
}
