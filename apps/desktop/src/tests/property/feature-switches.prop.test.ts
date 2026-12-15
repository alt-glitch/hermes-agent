/** The built-in features' on/off choices in main's storage (contrib/plugins-store.ts: pluginDecisions.v2, migrated
 *  from disabledPlugins.v1), over generated records, legacy lists and runs of switches. */
import { expect, test } from 'bun:test'
import fc from 'fast-check'

import { memoryKeyValue } from '../../core/kv'
import {
  BUILT_IN_FEATURES,
  createFeatureSwitches,
  DECISIONS_KEY,
  LEGACY_DISABLED_KEY,
  readDecisions,
  type BuiltInFeature,
} from '../../plugins/decisions'

const FEATURES: readonly BuiltInFeature[] = ['hermes-bots', 'kanban', 'radio']
const feature = fc.constantFrom(...FEATURES)
const otherId = fc.constantFrom('hello-runtime', 'my-disk-plugin', 'kanban', 'radio', 'hermes-bots')
const record = fc.dictionary(otherId, fc.oneof(fc.boolean(), fc.constant('yes'), fc.constant(1)))

test('no choice means the feature default: Agents on, Kanban and Radio off (main)', () => {
  const switches = createFeatureSwitches(memoryKeyValue())
  expect(switches.state.get()).toEqual({ 'hermes-bots': true, kanban: false, radio: false })
})

test('a v2 record wins; only booleans are choices; a damaged record is no choices', () => {
  fc.assert(
    fc.property(record, fc.option(fc.array(otherId), { nil: null }), (stored, legacy) => {
      const kv = memoryKeyValue()
      kv.set(DECISIONS_KEY, JSON.stringify(stored))
      if (legacy) kv.set(LEGACY_DISABLED_KEY, JSON.stringify(legacy))
      const state = createFeatureSwitches(kv).state.get()
      for (const id of FEATURES) {
        const value = stored[id]
        expect(state[id]).toBe(typeof value === 'boolean' ? value : BUILT_IN_FEATURES[id].defaultEnabled)
      }
    }),
  )
  const kv = memoryKeyValue()
  kv.set(DECISIONS_KEY, '{not json')
  kv.set(LEGACY_DISABLED_KEY, '["hermes-bots"]')
  expect(readDecisions(kv)).toEqual({})
})

test('without a v2 record, each id in the v1 disabled list is an explicit off', () => {
  fc.assert(
    fc.property(fc.array(otherId), legacy => {
      const kv = memoryKeyValue()
      kv.set(LEGACY_DISABLED_KEY, JSON.stringify(legacy))
      expect(readDecisions(kv)).toEqual(Object.fromEntries(legacy.map(id => [id, false])))
    }),
  )
})

test('a switch keeps every other id, migrates a v1 list, and the last choice per feature wins', () => {
  fc.assert(
    fc.property(
      record,
      fc.array(otherId),
      fc.array(fc.tuple(feature, fc.boolean())),
      (stored, legacy, flips) => {
        const kv = memoryKeyValue()
        if (legacy.length) kv.set(LEGACY_DISABLED_KEY, JSON.stringify(legacy))
        else kv.set(DECISIONS_KEY, JSON.stringify(stored))
        const before = readDecisions(kv)
        const switches = createFeatureSwitches(kv)
        for (const [id, on] of flips) switches.set(id, on)
        const after = readDecisions(kv)
        const last = new Map<string, boolean>(flips)
        for (const [id, on] of Object.entries(after))
          expect<boolean | undefined>(on).toBe(last.has(id) ? last.get(id) : before[id])
        for (const id of Object.keys(before)) expect(id in after).toBe(true)
        for (const [id] of flips) expect<boolean | undefined>(switches.state.get()[id]).toBe(last.get(id))
      },
    ),
  )
})
