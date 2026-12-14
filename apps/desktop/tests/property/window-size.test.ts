/**
 * The setup chat's window size (`window.size`, main's window-growth.ts): onboarding shows the chat
 * smaller, centred on its display; `normal` grows each side back to the normal size and never
 * shrinks a side the user made bigger. Generated displays and window rects.
 */

import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { defaultBounds, onboardingBounds, sizedFor } from '../../main/geometry.ts'

const workArea = fc.record({
  x: fc.integer({ min: -10_000, max: 10_000 }),
  y: fc.integer({ min: -10_000, max: 10_000 }),
  width: fc.integer({ min: 320, max: 7680 }),
  height: fc.integer({ min: 240, max: 4320 }),
})
const windowRect = fc.record({
  x: fc.integer({ min: -20_000, max: 20_000 }),
  y: fc.integer({ min: -20_000, max: 20_000 }),
  width: fc.integer({ min: 400, max: 8000 }),
  height: fc.integer({ min: 400, max: 5000 }),
})

test('onboarding: the setup chat size, centred, wholly on the display, whatever the window was', () => {
  fc.assert(
    fc.property(workArea, windowRect, (work, bounds) => {
      const next = sizedFor('onboarding', bounds, work)
      expect(next).not.toBeNull()
      if (next === null) return
      expect({ width: next.width, height: next.height }).toEqual(onboardingBounds(work))
      expect(next.width).toBeLessThanOrEqual(Math.max(work.width, 760))
      expect(next.width).toBeLessThanOrEqual(960)
      expect(next.height).toBeLessThanOrEqual(1000)
      if (next.width <= work.width && next.height <= work.height) {
        expect(next.x).toBeGreaterThanOrEqual(work.x)
        expect(next.y).toBeGreaterThanOrEqual(work.y)
        expect(next.x + next.width).toBeLessThanOrEqual(work.x + work.width + 1)
        expect(next.y + next.height).toBeLessThanOrEqual(work.y + work.height + 1)
      }
    }),
    { numRuns: 500 },
  )
})

test('normal: grows each side to the normal size, never shrinks one, and a second call changes nothing', () => {
  fc.assert(
    fc.property(workArea, windowRect, (work, bounds) => {
      const next = sizedFor('normal', bounds, work)
      const target = defaultBounds(work)
      if (next === null) {
        expect(bounds.width).toBeGreaterThanOrEqual(target.width)
        expect(bounds.height).toBeGreaterThanOrEqual(target.height)
        return
      }
      expect(next.width).toBe(Math.max(bounds.width, target.width))
      expect(next.height).toBe(Math.max(bounds.height, target.height))
      expect(sizedFor('normal', next, work)).toBeNull()
    }),
    { numRuns: 500 },
  )
})
