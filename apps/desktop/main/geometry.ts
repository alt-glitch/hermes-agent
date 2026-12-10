/**
 * Where the main window opens: the saved bounds when they still land on a display, otherwise a
 * share of the primary display's work area. Pure, so the rules are testable without Electron.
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

const overlap = (a: Rect, b: Rect): { width: number; height: number } => ({
  width: Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x),
  height: Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y),
})

export function restoredBounds(
  saved: WindowGeometry,
  workAreas: readonly Rect[],
  platform: NodeJS.Platform,
): Bounds {
  const capWidth = Math.max(MAIN_MIN.width, ...workAreas.map(a => a.width))
  const capHeight = Math.max(MAIN_MIN.height, ...workAreas.map(a => a.height))
  let width = clamp(saved.width, MAIN_MIN.width, capWidth)
  let height = clamp(saved.height, MAIN_MIN.height, capHeight)
  if (saved.x === null || saved.y === null) return { width, height }
  const rect: Rect = { x: saved.x, y: saved.y, width, height }
  // Windows saves full-screen bounds as normal ones; give such a window a windowed shape again.
  if (platform === 'win32' && saved.boundsCapturedFullScreen && !saved.isMaximized) {
    const area = workAreas.find(a => {
      const o = overlap(rect, a)
      return o.width > 0 && o.height > 0
    })
    if (area !== undefined) {
      return {
        width: clamp(Math.round(area.width * RECOVERED_RATIO), MAIN_MIN.width, area.width),
        height: clamp(Math.round(area.height * RECOVERED_RATIO), MAIN_MIN.height, area.height),
      }
    }
  }
  const area = workAreas.find(a => {
    const o = overlap(rect, a)
    return o.width >= MIN_VISIBLE && o.height >= MIN_VISIBLE
  })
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
