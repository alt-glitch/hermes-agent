import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { isSplit } from '../../panes/split'
import {
  arrangement,
  boundaries,
  canCut,
  cut,
  FULL,
  preset,
  regions,
  resize,
  selection,
  type Rect,
} from '../../panes/zones'
import { holds } from './support/holds'

const shape = (zones: readonly Rect[]) => zones.toSorted((a, b) => a.left - b.left || a.top - b.top)
const roundTrip = (zones: readonly Rect[]) => {
  const tree = arrangement(zones)
  if (tree === undefined) throw new Error('Lost a valid layout')
  expect(isSplit(tree)).toBe(true)
  expect(shape(regions(tree))).toEqual(shape(zones))
}

test('all four templates retain the same regions through resizing, including shared edges', () => {
  for (const kind of ['columns', 'rows', 'grid', 'priority'] as const) {
    for (let count = 1; count <= 8; count++) {
      const zones = preset(kind, count)
      expect(zones.length).toBe(count)
      roundTrip(zones)
      for (const edge of boundaries(zones)) roundTrip(resize(zones, edge, edge.position + 800))
    }
  }
})

const rect = (left: number, top: number, right: number, bottom: number) => ({
  left: left * 100,
  top: top * 100,
  right: right * 100,
  bottom: bottom * 100,
})

test('interlocked cuts must be untangled before applying; a merge expands until it stops cutting neighbors', () => {
  const a = rect(0, 0, 70, 30)
  const b = rect(70, 0, 100, 70)
  const zones = [a, b, rect(30, 70, 100, 100), rect(0, 30, 30, 100), rect(30, 30, 70, 70)]
  expect(arrangement(zones)).toBeUndefined()
  const merge = selection(zones, a, b)
  expect(merge.members.size).toBe(5)
  expect(arrangement(merge.merged)).toBeNull()
})

test('dragging and merging never creates gaps, overlaps, or a different rendered grid', () => {
  holds(
    fc.property(
      fc.array(fc.tuple(fc.nat(3), fc.nat(8), fc.nat(8), fc.nat(FULL)), { minLength: 5, maxLength: 35 }),
      steps => {
        let zones = preset('grid', 6)
        for (const [action, i, j, at] of steps) {
          const a = zones[i % zones.length]
          const b = zones[j % zones.length]
          if (!a || !b) throw new Error('no zone')
          const axis = action === 1 ? 'columns' : 'rows'
          if (action === 0) zones = selection(zones, a, b).merged
          else if (action === 3) {
            const edges = boundaries(zones)
            const edge = edges[i % edges.length]
            if (edge) zones = resize(zones, edge, at)
          } else if (canCut(a, axis, at)) zones = zones.flatMap(z => (z === a ? cut(a, axis, at) : [z]))
          expect(
            zones.reduce((area, zone) => area + (zone.right - zone.left) * (zone.bottom - zone.top), 0),
          ).toBe(FULL * FULL)
          for (const z of zones) {
            expect(z.left < z.right && z.top < z.bottom).toBe(true)
            expect(
              zones.some(
                r => r !== z && r.left < z.right && r.right > z.left && r.top < z.bottom && r.bottom > z.top,
              ),
            ).toBe(false)
          }
          if (arrangement(zones) !== undefined) roundTrip(zones)
        }
      },
    ),
    300,
  )
})
