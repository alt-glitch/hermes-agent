/**
 * The keep-awake offer (main's keep-awake-controller.ts and its tests): only a sleep the idle timer
 * caused (55 s or more without input), in the middle of a turn, with keep-awake off, earns the
 * offer on the next wake, and only once per computer, even across restarts.
 */

import { expect, test } from 'bun:test'
import fc from 'fast-check'
import type { KeepAwake } from '@hermes/desktop-ipc'
import { IDLE_SLEEP_MIN_SECONDS, SleepOffer } from '../../main/sleep-offer.ts'

const event = fc.oneof(
  fc.record({
    kind: fc.constant('suspend' as const),
    mode: fc.constantFrom<KeepAwake>('off', 'while-working', 'always'),
    working: fc.boolean(),
    idle: fc.integer({ min: 0, max: 600 }),
  }),
  fc.record({ kind: fc.constant('resume' as const), window: fc.boolean() }),
  fc.record({ kind: fc.constant('restart' as const) }),
)

test('the offer shows once, after an idle sleep mid-turn with keep-awake off, and never again', () => {
  fc.assert(
    fc.property(fc.array(event, { maxLength: 30 }), events => {
      // `stored` stands for keep-awake.json: it survives a restart; the window may be missing.
      let stored = false
      let window = true
      let shown = 0
      const fresh = () =>
        new SleepOffer({
          offered: () => stored,
          // The window shows it and says so (power.keepAwakeOffered), which stores the flag.
          offer: () => {
            if (window) {
              shown += 1
              stored = true
            }
            return window
          },
        })
      let offer = fresh()
      let earned = false
      for (const e of events) {
        if (e.kind === 'suspend') {
          offer.suspended(e.mode, e.working, e.idle)
          earned = e.mode === 'off' && e.working && e.idle >= IDLE_SLEEP_MIN_SECONDS
        } else if (e.kind === 'resume') {
          window = e.window
          const before = stored
          const now = offer.resumed()
          expect(now).toBe(earned && !before && e.window)
          earned = false
        } else {
          offer = fresh()
          earned = false
        }
      }
      expect(shown).toBeLessThanOrEqual(1)
      expect(stored).toBe(shown === 1)
    }),
    { numRuns: 1000 },
  )
})
