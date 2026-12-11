/**
 * Bug class D-RELAY (main's `hermes:window:relay`, `main.ts:13496`): main relayed a renderer's
 * message to `BrowserWindow.getAllWindows()`, which holds every window of the process, not only
 * ours (an OAuth or challenge window showing a remote page would hear it), and a window between
 * `destroy()` and its `closed` event is still in that list.
 *
 * Here: generated runs of windows opening (ours, and foreign ones main never registers), being
 * destroyed, their `closed` arriving later, and relays from any of them. Every relay must reach
 * exactly the live windows of ours other than the sender, and nothing when the sender is not ours.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import { WindowRegistry } from '../../main/windows/registry.ts'

class FakeWindow {
  readonly id: number
  destroyed = false
  constructor(id: number) {
    this.id = id
  }
  isDestroyed(): boolean {
    return this.destroyed
  }
}

type Op =
  | { readonly op: 'open'; readonly ours: boolean }
  | { readonly op: 'destroy'; readonly pick: number }
  | { readonly op: 'closed'; readonly pick: number }
  | { readonly op: 'relay'; readonly pick: number }

const ops = fc.array(
  fc.oneof(
    fc.record({ op: fc.constant('open' as const), ours: fc.boolean() }),
    fc.record({ op: fc.constant('destroy' as const), pick: fc.nat(20) }),
    fc.record({ op: fc.constant('closed' as const), pick: fc.nat(20) }),
    fc.record({ op: fc.constant('relay' as const), pick: fc.nat(20) }),
  ),
  { maxLength: 60 },
)

// A window destroyed whose `closed` has not run yet, and a relay in between.
const DESTROYED_NOT_CLOSED: Op[] = [
  { op: 'open', ours: true },
  { op: 'open', ours: true },
  { op: 'open', ours: false },
  { op: 'destroy', pick: 1 },
  { op: 'relay', pick: 0 },
  { op: 'relay', pick: 2 },
]

describe('window registry', () => {
  test('a relay reaches exactly the other live windows of ours, and nothing from a stranger', () => {
    fc.assert(
      fc.property(ops, run => {
        const registry = new WindowRegistry<FakeWindow>()
        const all: FakeWindow[] = []
        const ours = new Set<number>()
        const closed = new Set<number>()
        for (const step of run) {
          if (step.op === 'open') {
            const window = new FakeWindow(all.length + 1)
            all.push(window)
            if (step.ours) {
              ours.add(window.id)
              registry.add(window, { kind: 'session', sessionId: `s${window.id}`, profile: null })
            }
            continue
          }
          const window = all[step.pick % Math.max(1, all.length)]
          if (window === undefined) continue
          if (step.op === 'destroy') window.destroyed = true
          else if (step.op === 'closed') {
            if (!window.destroyed) continue
            closed.add(window.id)
            registry.remove(window.id)
          } else {
            const live = (w: FakeWindow): boolean => ours.has(w.id) && !w.destroyed && !closed.has(w.id)
            const expected = live(window) ? all.filter(w => w !== window && live(w)).map(w => w.id) : []
            expect(
              registry
                .relayTargets(window.id)
                .map(w => w.id)
                .toSorted((a, b) => a - b),
            ).toEqual(expected)
          }
        }
      }),
      { numRuns: 2000, examples: [[DESTROYED_NOT_CLOSED]] },
    )
  })
})
