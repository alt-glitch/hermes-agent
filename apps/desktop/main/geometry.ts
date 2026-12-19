/**
 * Where windows open: the main window at its saved bounds when they still land on a display,
 * otherwise a share of the primary display's work area; the overlays (HUD, pet, quick entry, wake
 * cue) by their own rules below. Pure, so the rules are testable without Electron.
 */

import type { WindowGeometry } from './settings.ts'

export interface Rect {
  readonly x: number
  readonly y: number
  readonly width: number
  readonly height: number
}

export interface Bounds {
  readonly width: number
  readonly height: number
  readonly x?: number
  readonly y?: number
}

export const MAIN_MIN = { width: 400, height: 620 } as const
export const SESSION_MIN = { width: 420, height: 620 } as const

/** A saved window keeps at least this much over a work area, so its title bar stays reachable. */
const MIN_VISIBLE = 48
/** A window restored from stale full-screen bounds gets this share of its display. */
const RECOVERED_RATIO = 0.8

const clamp = (value: number, low: number, high: number): number => Math.max(low, Math.min(value, high))

/** 88 % of the work area, at least 1280 x 820 and at most 1760 x 1100, never past the work area. */
const share = (fraction: number, length: number, min: number, max: number): number =>
  Math.min(clamp(Math.round(length * fraction), min, max), length)

export function defaultBounds(workArea: Rect): Bounds {
  return { width: share(0.88, workArea.width, 1280, 1760), height: share(0.88, workArea.height, 820, 1100) }
}

/** The setup chat's size (first-run onboarding): half as wide, 85 % as tall, 760-960 x 760-1000. */
export function onboardingBounds(workArea: Rect): Bounds {
  return { width: share(0.5, workArea.width, 760, 960), height: share(0.85, workArea.height, 760, 1000) }
}

/**
 * Where `window.size` puts the main window: `onboarding` sets the setup chat's size outright;
 * `normal` grows each side to the normal size and never shrinks one the user made bigger. Centred
 * on the work area; null when nothing changes.
 */
export function sizedFor(mode: 'normal' | 'onboarding', bounds: Rect, work: Rect): Rect | null {
  const target = mode === 'onboarding' ? onboardingBounds(work) : defaultBounds(work)
  const width = mode === 'onboarding' ? target.width : Math.max(bounds.width, target.width)
  const height = mode === 'onboarding' ? target.height : Math.max(bounds.height, target.height)
  if (mode === 'normal' && width === bounds.width && height === bounds.height) return null
  return {
    width,
    height,
    x: Math.round(work.x + (work.width - width) / 2),
    y: Math.round(work.y + (work.height - height) / 2),
  }
}

const overlap = (a: Rect, b: Rect): { width: number; height: number } => ({
  width: Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x),
  height: Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y),
})

/** A display as the window placement sees it: where windows may go, and the whole screen. */
export interface Screen {
  readonly workArea: Rect
  readonly bounds: Rect
}

/** Legacy snapshots carry no full-screen flag: only bounds within this many pixels of a screen count. */
const LEGACY_EXACT = 2

/**
 * The work area a Windows snapshot taken in full screen belongs to, or null. Windows saves
 * full-screen bounds as normal ones, leaving no restore-down size (main window-state.ts
 * staleFullscreenWorkArea): a snapshot flagged at save time recovers on the work area it covers;
 * an older one, saved before the flag, only when it is exactly a display's work area or bounds, so
 * a window the user sized to 90-something percent is never touched.
 */
function staleFullScreen(saved: WindowGeometry, screens: readonly Screen[]): Rect | null {
  if (saved.isMaximized || saved.x === null || saved.y === null) return null
  // As saved (never smaller than the main window's minimum), before any display caps it.
  const rect: Rect = {
    x: saved.x,
    y: saved.y,
    width: Math.max(MAIN_MIN.width, saved.width),
    height: Math.max(MAIN_MIN.height, saved.height),
  }
  if (saved.boundsCapturedFullScreen) {
    return (
      screens.find(({ workArea }) => {
        const o = overlap(rect, workArea)
        return o.width > 0 && o.height > 0
      })?.workArea ?? null
    )
  }
  const exact = (r: Rect): boolean =>
    Math.abs(rect.x - r.x) <= LEGACY_EXACT &&
    Math.abs(rect.y - r.y) <= LEGACY_EXACT &&
    Math.abs(rect.width - r.width) <= LEGACY_EXACT &&
    Math.abs(rect.height - r.height) <= LEGACY_EXACT
  return screens.find(({ workArea, bounds }) => exact(workArea) || exact(bounds))?.workArea ?? null
}

export function restoredBounds(
  saved: WindowGeometry,
  screens: readonly Screen[],
  platform: NodeJS.Platform,
): Bounds {
  const workAreas = screens.map(screen => screen.workArea)
  const capWidth = Math.max(MAIN_MIN.width, ...workAreas.map(a => a.width))
  const capHeight = Math.max(MAIN_MIN.height, ...workAreas.map(a => a.height))
  let width = clamp(saved.width, MAIN_MIN.width, capWidth)
  let height = clamp(saved.height, MAIN_MIN.height, capHeight)
  if (saved.x === null || saved.y === null) return { width, height }
  const rect: Rect = { x: saved.x, y: saved.y, width, height }
  // Only on Windows, where the broken transition happens: a tiling window manager's or the user's
  // near-full-screen layout elsewhere stays as it was.
  const stale = platform === 'win32' ? staleFullScreen(saved, screens) : null
  if (stale !== null) {
    return {
      width: clamp(Math.round(stale.width * RECOVERED_RATIO), MAIN_MIN.width, stale.width),
      height: clamp(Math.round(stale.height * RECOVERED_RATIO), MAIN_MIN.height, stale.height),
    }
  }
  // The work area holding most of the window (main matchingWorkArea), with a grab's worth on each axis.
  let area: Rect | undefined
  let most = 0
  for (const candidate of workAreas) {
    const o = overlap(rect, candidate)
    if (o.width < MIN_VISIBLE || o.height < MIN_VISIBLE || o.width * o.height <= most) continue
    area = candidate
    most = o.width * o.height
  }
  if (area === undefined) return { width, height }
  width = clamp(width, MAIN_MIN.width, area.width)
  height = clamp(height, MAIN_MIN.height, area.height)
  return {
    width,
    height,
    x: clamp(saved.x, area.x, area.x + area.width - width),
    y: clamp(saved.y, area.y, area.y + area.height - height),
  }
}

// The windows beyond the main one.

export interface Size {
  readonly width: number
  readonly height: number
}

export interface Point {
  readonly x: number
  readonly y: number
}

export const HUD_MIN: Size = { width: 380, height: 160 }
export const PET_MIN = 80
export const BROWSER_SIZE: Size = { width: 960, height: 720 }
export const BROWSER_MIN: Size = { width: 480, height: 400 }
export const WAKE_SIZE: Size = { width: 176, height: 52 }

const HUD_SIZE: Size = { width: 620, height: 320 }
const HUD_BOTTOM_MARGIN = 72
const QUICK_ENTRY_SIZE: Size = { width: 640, height: 168 }
const QUICK_ENTRY_TOP = 0.22
const CASCADE = 32
/** An overlay keeps at least this much over a work area in each direction, so it can be grabbed. */
export const OVERLAY_MIN_VISIBLE = 40

const area = (r: Rect): number => Math.max(0, r.width) * Math.max(0, r.height)
const overlapArea = (a: Rect, b: Rect): number => {
  const o = overlap(a, b)
  return o.width > 0 && o.height > 0 ? o.width * o.height : 0
}

/** The HUD's first place: a wide, short bar centred near the bottom of the display, like a game's chat. */
export function hudDefault(work: Rect): Rect {
  const width = Math.min(HUD_SIZE.width, work.width)
  const height = Math.min(HUD_SIZE.height, work.height)
  return {
    width,
    height,
    x: Math.round(work.x + (work.width - width) / 2),
    y: Math.round(Math.max(work.y, work.y + work.height - height - HUD_BOTTOM_MARGIN)),
  }
}

/**
 * A remembered overlay rect on today's displays: kept as it was while enough of it is still over
 * some work area to grab, otherwise `fallback` (a display was unplugged, or the layout changed).
 */
export function restoredOverlay(saved: Rect, workAreas: readonly Rect[], fallback: Rect): Rect {
  const visible = workAreas.some(a => {
    const o = overlap(saved, a)
    return (
      o.width >= Math.min(OVERLAY_MIN_VISIBLE, a.width) && o.height >= Math.min(OVERLAY_MIN_VISIBLE, a.height)
    )
  })
  return visible ? saved : fallback
}

/** `rect` moved, and shrunk if it must, to lie wholly inside `work`; never smaller than `min`. */
export function inside(rect: Rect, work: Rect, min: Size): Rect {
  const width = clamp(Math.round(rect.width), min.width, Math.max(min.width, Math.round(work.width)))
  const height = clamp(Math.round(rect.height), min.height, Math.max(min.height, Math.round(work.height)))
  return {
    width,
    height,
    x: clamp(Math.round(rect.x), work.x, work.x + work.width - width),
    y: clamp(Math.round(rect.y), work.y, work.y + work.height - height),
  }
}

/**
 * Where the pet may sit: wholly inside the work area it overlaps most; one on no display at all
 * is centred on `home` (the main window's display), because a transparent, non-activating window
 * that is mostly off screen can never be found again.
 */
export function placedInside(
  requested: Rect,
  workAreas: readonly Rect[],
  home: Rect | null,
  min: Size,
): Rect {
  let best: Rect | null = null
  for (const a of workAreas) {
    if (overlapArea(requested, a) > (best === null ? 0 : overlapArea(requested, best))) best = a
  }
  if (best !== null) return inside(requested, best, min)
  const target = home ?? workAreas[0]
  if (target === undefined) return requested
  const placed = inside(requested, target, min)
  return {
    ...placed,
    x: Math.round(target.x + (target.width - placed.width) / 2),
    y: Math.round(target.y + (target.height - placed.height) / 2),
  }
}

/** Quick entry: centred, a fifth of the way down the display the cursor is on, wholly inside it. */
export function quickEntryBounds(work: Rect): Rect {
  const width = Math.min(QUICK_ENTRY_SIZE.width, work.width)
  const height = Math.min(QUICK_ENTRY_SIZE.height, work.height)
  return {
    width,
    height,
    x: Math.round(work.x + (work.width - width) / 2),
    y: Math.round(clamp(work.y + work.height * QUICK_ENTRY_TOP, work.y, work.y + work.height - height)),
  }
}

/** The wake cue: centred on the top edge of the display. */
export function wakeBounds(display: Rect): Rect {
  return {
    ...WAKE_SIZE,
    x: Math.round(display.x + (display.width - WAKE_SIZE.width) / 2),
    y: Math.round(display.y),
  }
}

/**
 * The HUD origin that puts `anchor` (page pixels, scaled by the page zoom) under the cursor, kept
 * with at least a grab's width over the cursor's work area.
 */
export function snapOrigin(cursor: Point, anchor: Point, size: Size, zoom: number, work: Rect): Point {
  const scale = Number.isFinite(zoom) && zoom > 0 ? zoom : 1
  const x = Math.round(cursor.x - anchor.x * scale)
  const y = Math.round(cursor.y - anchor.y * scale)
  return {
    x: clamp(x, work.x + OVERLAY_MIN_VISIBLE - size.width, work.x + work.width - OVERLAY_MIN_VISIBLE),
    y: clamp(y, work.y + OVERLAY_MIN_VISIBLE - size.height, work.y + work.height - OVERLAY_MIN_VISIBLE),
  }
}

/** The cursor in the window's page pixels, or null outside it (the HUD's hit test on Wayland). */
export function cursorInWindow(cursor: Point, bounds: Rect, zoom: number): Point | null {
  const dx = cursor.x - bounds.x
  const dy = cursor.y - bounds.y
  if (dx < 0 || dy < 0 || dx >= bounds.width || dy >= bounds.height) return null
  const scale = Number.isFinite(zoom) && zoom > 0 ? zoom : 1
  return { x: dx / scale, y: dy / scale }
}

/** A new instance window steps down and right of the one it came from, then lands like a restored main window. */
export function cascaded(source: Rect, screens: readonly Screen[], platform: NodeJS.Platform): Bounds {
  return restoredBounds(
    {
      x: source.x + CASCADE,
      y: source.y + CASCADE,
      width: source.width,
      height: source.height,
      isMaximized: false,
      boundsCapturedFullScreen: false,
    },
    screens,
    platform,
  )
}

/** The work area holding `point`, else the nearest by centre distance. */
export function workAreaAt(point: Point, workAreas: readonly Rect[]): Rect | null {
  let best: Rect | null = null
  let bestDistance = Infinity
  for (const a of workAreas) {
    if (point.x >= a.x && point.x < a.x + a.width && point.y >= a.y && point.y < a.y + a.height) return a
    const distance = Math.hypot(point.x - (a.x + a.width / 2), point.y - (a.y + a.height / 2))
    if (distance < bestDistance && area(a) > 0) {
      best = a
      bestDistance = distance
    }
  }
  return best
}
