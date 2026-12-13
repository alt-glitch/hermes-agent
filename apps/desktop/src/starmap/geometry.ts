/**
 * The disk the Star Map is drawn on: a ring of time seen from above at a tilt, the camera that frames
 * it, and how big each glyph is. All world units; the camera turns them into CSS pixels.
 */

import type { StarNode } from './graph'

/** The empty core's radius and the outer edge of the reference (five-ring) disk. */
export const RING_INNER = 58
export const RING_OUTER = 340
export const RING_STEPS = 4
export const ZOOM_MIN = 0.3
export const ZOOM_MAX = 5
const FIT_PADDING = 80
/** Vertical squash: "looking down at a tilted disk". */
export const TILT = 1

export interface Viewport {
  readonly k: number
  readonly x: number
  readonly y: number
}

export type Shape = 'circle' | 'diamond' | 'hexagon' | 'square' | 'triangle'

export const NODE_SHAPE: Readonly<Record<StarNode['kind'], Shape>> = { memory: 'diamond', skill: 'circle' }

export const clamp = (value: number, lo: number, hi: number): number => Math.max(lo, Math.min(hi, value))

/** FNV-1a: a stable seed per node id (its angle on the disk, its ignite jitter). */
export const hash = (input: string): number => {
  let h = 2166136261
  for (let i = 0; i < input.length; i += 1) {
    h ^= input.charCodeAt(i)
    h = Math.imul(h, 16777619)
  }
  return h >>> 0
}

/** A memory is a fixed diamond; a skill grows with use, shrinks when archived or stale, swells when pinned. */
export const nodeRadius = (node: StarNode): number => {
  if (node.kind === 'memory') return 4.4
  const base = node.state === 'archived' || node.state === 'stale' ? 2.4 : 3
  return base + Math.sqrt(Math.max(0, node.use_count)) * 0.55 + (node.pinned ? 0.8 : 0)
}

/** Old content quiet, recent content bright: two smoothstep legs through a midpoint. */
const AGE = { mid: 0.52, midInk: 0.74, newInk: 0.95, oldInk: 0.42 }
const smooth = (p: number): number => p * p * (3 - 2 * p)

export const recencyInk = (recency: number): number => {
  const t = clamp(recency, 0, 1)
  if (t <= AGE.mid) return AGE.oldInk + (AGE.midInk - AGE.oldInk) * smooth(t / AGE.mid)
  return AGE.midInk + (AGE.newInk - AGE.midInk) * smooth((t - AGE.mid) / (1 - AGE.mid))
}

/** Trace a glyph of radius `r` centred on (x, y): diamonds and triangles point up, hexagons sit flat. */
export const shapePath = (
  ctx: CanvasRenderingContext2D,
  shape: Shape,
  x: number,
  y: number,
  r: number,
): void => {
  ctx.beginPath()
  if (shape === 'square') {
    ctx.rect(x - r, y - r, r * 2, r * 2)
    return
  }
  if (shape === 'circle') {
    ctx.arc(x, y, r, 0, Math.PI * 2)
    return
  }
  const corners = shape === 'diamond' ? 4 : shape === 'triangle' ? 3 : 6
  const turn = shape === 'hexagon' ? Math.PI / 6 : -Math.PI / 2
  for (let i = 0; i < corners; i += 1) {
    const angle = turn + (i / corners) * Math.PI * 2
    const px = x + Math.cos(angle) * r
    const py = y + Math.sin(angle) * r
    if (i === 0) ctx.moveTo(px, py)
    else ctx.lineTo(px, py)
  }
  ctx.closePath()
}

/**
 * The camera that fits a disk of radius `outer` into a `w`×`h` view, a little below centre (the
 * timeline above weighs the top down). It never zooms out past the reference disk: a bigger map is
 * panned, not shrunk; a smaller one (few rings, the core during playback) zooms in, up to 2.2×.
 */
export const fitViewport = (w: number, h: number, outer: number = RING_OUTER): Viewport => {
  if (w <= 0 || h <= 0) return { k: 1, x: w / 2, y: h / 2 }
  const fit = (r: number): number => {
    const span = (r + 30) * 2
    return Math.min((w - FIT_PADDING * 2) / span, (h - FIT_PADDING * 2) / (span * TILT), 2.2)
  }
  return {
    k: clamp(Math.max(fit(outer), fit(RING_OUTER)), ZOOM_MIN, ZOOM_MAX),
    x: w / 2,
    y: h / 2 + h * 0.05,
  }
}

/** The radius of recency `rec` (0 at the core) on a disk of radius `outer`. */
export const radiusForRecency = (rec: number, outer: number = RING_OUTER): number =>
  RING_INNER + rec * (outer - RING_INNER)

/**
 * The scale of the map at rest. Glyphs size against it, not the live camera, so a playback zoom moves
 * where they sit without inflating them.
 */
export const restingScale = (w: number, h: number, outermost: number | undefined): number =>
  fitViewport(w, h, outermost ?? RING_OUTER).k

/** Squared distance from (px, py) to the segment a→b, for hit-testing lines. */
export const segmentDistanceSq = (
  px: number,
  py: number,
  ax: number,
  ay: number,
  bx: number,
  by: number,
): number => {
  const dx = bx - ax
  const dy = by - ay
  const length = dx * dx + dy * dy
  const t = length ? clamp(((px - ax) * dx + (py - ay) * dy) / length, 0, 1) : 0
  return (px - (ax + dx * t)) ** 2 + (py - (ay + dy * t)) ** 2
}
