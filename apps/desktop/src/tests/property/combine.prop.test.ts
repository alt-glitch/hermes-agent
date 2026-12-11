/**
 * Several stores read as one (`combine`), the way the chat lists read every profile's chats. React
 * and its compiler memoize on identity, so the combined value must be the same list exactly while no
 * member changed, a new list after any member changed, and every member's change must reach a
 * subscriber. The bug this guards: lists read from mutable stores during render went stale once the
 * React Compiler memoized them (the portal's Pinned section vanished under the Vite build).
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'

import { combine, createStore } from '../../core/store'
import { holds } from './support/holds'

type Step =
  | { readonly kind: 'set'; readonly pick: number; readonly value: number }
  | { readonly kind: 'read' }

const step: fc.Arbitrary<Step> = fc.oneof(
  fc.record({ kind: fc.constant('set' as const), pick: fc.nat(), value: fc.integer({ min: 0, max: 3 }) }),
  fc.constant({ kind: 'read' as const }),
)

describe('combine', () => {
  test('same list while nothing changed, a new one and a notification when a member did', () => {
    holds(
      fc.property(
        fc.array(fc.integer({ min: 0, max: 3 }), { maxLength: 4 }),
        fc.array(step),
        (initial, steps) => {
          const stores = initial.map(value => createStore(value))
          const all = combine(stores)
          let notified = 0
          const stop = all.subscribe(() => notified++)
          let seen = all.get()
          let expectedNotes = 0
          for (const s of steps) {
            if (s.kind === 'read') {
              const values = stores.map(store => store.get())
              const now = all.get()
              expect(now === seen).toBe(values.every((value, i) => value === seen[i]))
              expect(now).toEqual(values)
              seen = now
              continue
            }
            const store = stores.length === 0 ? undefined : stores[s.pick % stores.length]
            if (store === undefined) continue
            if (store.get() !== s.value) expectedNotes++
            store.set(s.value)
          }
          expect(notified).toBe(expectedNotes)
          stop()
          stores[0]?.set((stores[0]?.get() ?? 0) + 1)
          expect(notified).toBe(expectedNotes)
        },
      ),
      300,
    )
  })
})
