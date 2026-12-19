/**
 * Bug class D-GEOM (main's `hud-state.json` restore, the pet overlay's #85092): a window placed
 * from a remembered spot or a computed one lands where the user cannot reach it. The HUD saved on
 * a since-unplugged monitor came back off screen; the pet, a transparent non-activating window,
 * "vanished" when it was mostly off screen. Overlays have no title bar and no taskbar entry, so
 * an unreachable one is lost for good.
 *
 * Here: generated display layouts (1 to 4 work areas anywhere in a 20k-pixel plane) and
 * generated rects (any size, any place, including far off every display). Each placement rule
 * must land reachable: the HUD keeps a grab's width over some work area, the pet and quick entry
 * lie wholly inside one, a snapped HUD keeps a grab's width over the cursor's display, and an
 * instance window cascades onto a display.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import {
  cascaded,
  hudDefault,
  OVERLAY_MIN_VISIBLE,
  PET_MIN,
  placedInside,
  quickEntryBounds,
  restoredOverlay,
  snapOrigin,
} from '../../main/geometry.ts'
import type { Rect } from '../../main/geometry.ts'

const workArea = fc.record({
  x: fc.integer({ min: -10_000, max: 10_000 }),
  y: fc.integer({ min: -10_000, max: 10_000 }),
  width: fc.integer({ min: 320, max: 7680 }),
  height: fc.integer({ min: 240, max: 4320 }),
})
const layout = fc.array(workArea, { minLength: 1, maxLength: 4 })
// The main window needs 400 x 620; a display smaller than that cannot hold an app window at all.
const appLayout = fc.array(
  fc.record({
    x: fc.integer({ min: -10_000, max: 10_000 }),
    y: fc.integer({ min: -10_000, max: 10_000 }),
    width: fc.integer({ min: 800, max: 7680 }),
    height: fc.integer({ min: 700, max: 4320 }),
  }),
  { minLength: 1, maxLength: 4 },
)
const anyRect = fc.record({
  x: fc.integer({ min: -50_000, max: 50_000 }),
  y: fc.integer({ min: -50_000, max: 50_000 }),
  width: fc.integer({ min: 1, max: 20_000 }),
  height: fc.integer({ min: 1, max: 20_000 }),
})

const overlap = (a: Rect, b: Rect): { width: number; height: number } => ({
  width: Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x),
  height: Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y),
})
const grabbable = (r: Rect, areas: readonly Rect[]): boolean =>
  areas.some(a => {
    const o = overlap(r, a)
    return o.width >= OVERLAY_MIN_VISIBLE && o.height >= OVERLAY_MIN_VISIBLE
  })
const within = (r: Rect, a: Rect): boolean =>
  r.x >= a.x && r.y >= a.y && r.x + r.width <= a.x + a.width && r.y + r.height <= a.y + a.height

// The reproduced cases: a HUD saved on a second monitor that is gone, and a pet saved there.
const UNPLUGGED: [Rect, Rect[]] = [
  { x: 2400, y: 300, width: 620, height: 320 },
  [{ x: 0, y: 0, width: 1920, height: 1040 }],
]

describe('window placement', () => {
  test('a remembered HUD comes back grabbable on the displays there are now', () => {
    fc.assert(
      fc.property(anyRect, layout, fc.nat(3), (saved, areas, at) => {
        const cursorArea = areas[at % areas.length] as Rect
        const placed = restoredOverlay(saved, areas, hudDefault(cursorArea))
        expect(grabbable(placed, areas)).toBe(true)
      }),
      { numRuns: 2000, examples: [[UNPLUGGED[0], UNPLUGGED[1], 0]] },
    )
  })

  test('the default HUD place lies inside the display it is for', () => {
    fc.assert(
      fc.property(workArea, area => {
        expect(within(hudDefault(area), area)).toBe(true)
      }),
    )
  })

  test('the pet always lands wholly inside one work area, whatever it asked for', () => {
    fc.assert(
      fc.property(anyRect, layout, fc.option(fc.nat(3)), (requested, areas, home) => {
        const homeArea = home === null ? null : (areas[home % areas.length] as Rect)
        const placed = placedInside(requested, areas, homeArea, { width: PET_MIN, height: PET_MIN })
        expect(placed.width).toBeGreaterThanOrEqual(PET_MIN)
        expect(areas.some(a => within(placed, a))).toBe(true)
      }),
      { numRuns: 2000, examples: [[UNPLUGGED[0], UNPLUGGED[1], null]] },
    )
  })

  test('quick entry opens wholly inside the display under the cursor', () => {
    fc.assert(
      fc.property(workArea, area => {
        expect(within(quickEntryBounds(area), area)).toBe(true)
      }),
    )
  })

  test('a HUD snapped under the cursor stays grabbable on that display, at any page zoom', () => {
    fc.assert(
      fc.property(
        workArea,
        fc.record({
          x: fc.integer({ min: -50_000, max: 50_000 }),
          y: fc.integer({ min: -50_000, max: 50_000 }),
        }),
        fc.record({
          width: fc.integer({ min: 380, max: 4000 }),
          height: fc.integer({ min: 160, max: 3000 }),
        }),
        fc.double({ min: -2, max: 5, noNaN: true }),
        (area, cursor, size, zoom) => {
          const origin = snapOrigin(cursor, { x: size.width / 2, y: 48 }, size, zoom, area)
          expect(grabbable({ ...origin, ...size }, [area])).toBe(true)
        },
      ),
      { numRuns: 2000 },
    )
  })

  test('a new instance window cascades onto a display', () => {
    fc.assert(
      fc.property(anyRect, appLayout, (source, areas) => {
        const placed = cascaded(
          source,
          areas.map(area => ({ workArea: area, bounds: area })),
          'linux',
        )
        // Without a place the window system centres it, which is on screen by definition.
        if (placed.x === undefined || placed.y === undefined) return
        expect(areas.some(a => within({ x: placed.x ?? 0, y: placed.y ?? 0, ...placed }, a))).toBe(true)
      }),
      { numRuns: 2000 },
    )
  })
})
