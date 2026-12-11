/**
 * Watch storms (`main`'s #118974 and watch-storm-breaker.ts: Windows delivered 180k events a
 * second on one folder; and a throttle that drops the tail of a burst leaves the preview showing
 * a stale file): generated bursts of raw events, driven through `coalesce` with its wake-ups
 * delivered on time.
 *
 * Asserted for every sequence: every event is reported (an emit at or after it) within
 * `maxWaitMs`, and the last one within `quietMs`, so the final change of a burst is never
 * dropped or held back; emits are at least `quietMs` apart, so a storm costs at most one report
 * per `quietMs`; and nothing is reported without an event.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import { coalesce } from '../../main/workspace/watch.ts'
import type { CoalesceOptions, Pending } from '../../main/workspace/watch.ts'

/** Runs events (absolute times, ascending) and the wake-ups they ask for; returns the emit times. */
function simulate(events: readonly number[], options: CoalesceOptions): number[] {
  let state: Pending = { kind: 'idle' }
  const emits: number[] = []
  /** Applies one input; returns the wake-up it asks for. */
  const apply = (input: { type: 'event' | 'wake'; at: number }): number | null => {
    const step = coalesce(state, input, options)
    state = step.state
    if (step.emit) emits.push(input.at)
    return step.wakeAt
  }
  let wake: number | null = null
  for (const at of events) {
    for (let due = wake; due !== null && due <= at; due = wake) wake = apply({ type: 'wake', at: due })
    wake = apply({ type: 'event', at })
  }
  for (let guard = 0; wake !== null && guard < 1000; guard += 1) wake = apply({ type: 'wake', at: wake })
  return emits
}

const options = fc
  .tuple(fc.integer({ min: 1, max: 500 }), fc.integer({ min: 0, max: 3000 }))
  .map(([quietMs, extra]) => ({ quietMs, maxWaitMs: quietMs + extra }))

// Bursts: many events microseconds apart, then quiet gaps; times are integers in milliseconds.
const events = fc
  .array(fc.oneof(fc.integer({ min: 0, max: 3 }), fc.integer({ min: 0, max: 5000 })), { maxLength: 300 })
  .map(gaps => {
    let at = 0
    return gaps.map(gap => (at += gap))
  })

describe('watch coalescing never drops the final state and bounds a storm', () => {
  test('generated bursts', () => {
    fc.assert(
      fc.property(events, options, (times, opts) => {
        const emits = simulate(times, opts)
        for (const at of times) {
          expect(emits.some(emit => emit >= at && emit <= at + opts.maxWaitMs)).toBe(true)
        }
        const last = times.at(-1)
        if (last !== undefined)
          expect(emits.some(emit => emit >= last && emit <= last + opts.quietMs)).toBe(true)
        for (let i = 1; i < emits.length; i += 1) {
          expect((emits[i] ?? 0) - (emits[i - 1] ?? 0)).toBeGreaterThanOrEqual(
            Math.min(opts.quietMs, opts.maxWaitMs),
          )
        }
        expect(emits.length).toBeLessThanOrEqual(times.length)
        if (times.length === 0) expect(emits).toEqual([])
      }),
      {
        numRuns: 2000,
        examples: [
          // A storm longer than maxWait, then the one write the preview waits for.
          [[...Array.from({ length: 200 }, (_, i) => i), 1500], { quietMs: 100, maxWaitMs: 300 }],
          [[0, 0, 0], { quietMs: 1, maxWaitMs: 1 }],
        ],
      },
    )
  })
})
