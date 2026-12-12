/** Edit a tiling as rectangles in hundredths of a percent. A split tree is
 * only needed at Apply. This lets a user merge across an earlier cut. */
import type { Axis, Split } from './split'

export interface Rect {
  readonly left: number
  readonly right: number
  readonly top: number
  readonly bottom: number
}

export const FULL = 10_000
const MIN = 500
const whole: Rect = { left: 0, right: FULL, top: 0, bottom: FULL }
export const pct = (value: number): string => value / 100 + '%'

export const cut = (rect: Rect, axis: Axis, position: number): readonly [Rect, Rect] =>
  axis === 'columns'
    ? [
        { ...rect, right: position },
        { ...rect, left: position },
      ]
    : [
        { ...rect, bottom: position },
        { ...rect, top: position },
      ]

const sides = (axis: Axis): readonly [keyof Rect, keyof Rect] =>
  axis === 'columns' ? ['left', 'right'] : ['top', 'bottom']

export const regions = (tree: Split, area: Rect = whole): readonly Rect[] => {
  if (!tree) return [area]
  const [start, end] = sides(tree.axis)
  const [first, second] = cut(
    area,
    tree.axis,
    Math.round(area[start] + ((area[end] - area[start]) * tree.share) / 100),
  )
  return [...regions(tree.first, first), ...regions(tree.second, second)]
}

type Template = Axis | 'grid' | 'priority'
export const preset = (kind: Template, count: number): readonly Rect[] => {
  if (kind === 'priority' && count === 2) return cut(whole, 'columns', 6667)
  if (kind === 'priority' && count === 3) {
    const [first, other] = cut(whole, 'columns', 2500)
    return [first, ...cut(other, 'columns', 7500)]
  }
  const rows = kind === 'columns' ? 1 : kind === 'rows' ? count : Math.floor(Math.sqrt(count))
  const columns = Math.ceil(count / rows)
  return Array.from({ length: count }, (_, index) => {
    const row = Math.floor(index / columns)
    const column = index % columns
    return {
      left: Math.round((column * FULL) / columns),
      top: Math.round((row * FULL) / rows),
      right: index === count - 1 ? FULL : Math.round(((column + 1) * FULL) / columns),
      bottom: Math.round(((row + 1) * FULL) / rows),
    }
  })
}

const overlaps = (a: Rect, b: Rect): boolean =>
  a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top

/** Expand until the proposed merge no longer cuts through another rectangle. */
export const selection = (zones: readonly Rect[], a: Rect, b: Rect) => {
  let bounds = {
    left: Math.min(a.left, b.left),
    right: Math.max(a.right, b.right),
    top: Math.min(a.top, b.top),
    bottom: Math.max(a.bottom, b.bottom),
  }
  const members = new Set<Rect>()
  for (;;) {
    const next = zones.find(rect => !members.has(rect) && overlaps(bounds, rect))
    if (!next) break
    members.add(next)
    bounds = {
      left: Math.min(next.left, bounds.left),
      right: Math.max(next.right, bounds.right),
      top: Math.min(next.top, bounds.top),
      bottom: Math.max(next.bottom, bounds.bottom),
    }
  }
  return { members, merged: [...zones.filter(rect => !members.has(rect)), bounds] }
}

export interface Edge {
  readonly axis: Axis
  readonly position: number
  readonly from: number
  readonly to: number
}

/** Collinear touching edges form one handle. Separated segments can move independently. */
export const boundaries = (zones: readonly Rect[]): readonly Edge[] => {
  const result: Edge[] = []
  for (const axis of ['columns', 'rows'] as const) {
    const [, end] = sides(axis)
    const [from, to] = sides(axis === 'columns' ? 'rows' : 'columns')
    const ordered = zones
      .filter(zone => zone[end] < FULL)
      .toSorted((a, b) => a[end] - b[end] || a[from] - b[from])
    for (const zone of ordered) {
      const last = result.at(-1)
      if (last && last.axis === axis && last.position === zone[end] && last.to === zone[from])
        result[result.length - 1] = { ...last, to: zone[to] }
      else result.push({ axis, position: zone[end], from: zone[from], to: zone[to] })
    }
  }
  return result
}

export const resize = (zones: readonly Rect[], edge: Edge, position: number): readonly Rect[] => {
  const [start, end] = sides(edge.axis)
  const [a, b] = sides(edge.axis === 'columns' ? 'rows' : 'columns')
  const touches = (rect: Rect) => rect[a] < edge.to && rect[b] > edge.from
  let at = position
  for (const zone of zones) {
    if (!touches(zone)) continue
    if (zone[start] === edge.position) at = Math.min(at, zone[end] - MIN)
    if (zone[end] === edge.position) at = Math.max(at, zone[start] + MIN)
  }
  return zones.map(zone => {
    if (!touches(zone)) return zone
    if (zone[start] === edge.position) return { ...zone, [start]: at }
    if (zone[end] === edge.position) return { ...zone, [end]: at }
    return zone
  })
}

export const canCut = (rect: Rect, axis: Axis, at: number): boolean => {
  const [start, end] = sides(axis)
  return rect[start] + MIN <= at && rect[end] - MIN >= at
}

/** Find a seam spanning the whole area, preferring balanced cuts. Interlocked
 * regions may have no such seam. Keep that drawing editable until it has one. */
export const arrangement = (zones: readonly Rect[], area: Rect = whole): Split | undefined => {
  if (zones.length === 1) return null
  for (const axis of ['columns', 'rows'] as const) {
    const [start, end] = sides(axis)
    const middle = (area[start] + area[end]) / 2
    const candidates = [...new Set(zones.map(rect => rect[end]))].toSorted(
      (a, b) => Math.abs(middle - a) - Math.abs(middle - b),
    )
    for (const at of candidates) {
      if (at >= area[end] || at <= area[start] || zones.some(rect => rect[start] < at && rect[end] > at))
        continue
      const [left, right] = cut(area, axis, at)
      const first = arrangement(
        zones.filter(rect => rect[end] <= at),
        left,
      )
      const second = arrangement(
        zones.filter(rect => rect[start] >= at),
        right,
      )
      if (first === undefined || second === undefined) return undefined
      return { axis, first, second, share: (100 * (at - area[start])) / (area[end] - area[start]) }
    }
  }
  return undefined
}
