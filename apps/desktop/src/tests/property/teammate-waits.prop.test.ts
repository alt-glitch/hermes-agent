/** The "Waiting on teammates" strip's rules from main's plugins/hermes-bots/teammate-waits.test.ts: only a failure
 * can be dismissed, a failure always reads in plain words in every bundled locale, and an age never goes backwards. */
import { expect, test } from 'bun:test'
import { newSessionId, RpcError, type TeammateDelivery } from '@hermes/wire'
import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import fc from 'fast-check'

import {
  compactAge,
  failureReason,
  isOwnBotChat,
  pollFailure,
  teammateFor,
  visibleDeliveries,
} from '../../bots/teammate-waits-rules'
import { holds } from './support/holds'

const STATES = ['queued', 'claimed', 'working', 'waiting_on_you', 'failed'] as const
const row = fc.record({
  delivery_id: fc.string({ minLength: 1, maxLength: 4 }),
  target: fc.constant('scribe'),
  target_handle: fc.constant('scribe'),
  state: fc.constantFrom(...STATES),
  since: fc.nat(),
  preview: fc.string(),
  waiting_on: fc.constant(null),
  reason: fc.constant(null),
  error: fc.constant(null),
}) satisfies fc.Arbitrary<TeammateDelivery>

test('only a failure can be dismissed; a live wait never hides', () => {
  holds(
    fc.property(
      fc.array(row),
      fc.dictionary(fc.string({ minLength: 1, maxLength: 4 }), fc.constant(true as const)),
      (rows, dismissed) => {
        const shown = visibleDeliveries(rows, dismissed)
        expect(shown).toEqual(rows.filter(r => r.state !== 'failed' || !dismissed[r.delivery_id]))
        for (const r of rows) if (r.state !== 'failed') expect(shown).toContain(r)
      },
    ),
    300,
  )
})

const LOCALES = join(import.meta.dir, '..', '..', '..', 'locales')
interface Bundle {
  readonly messages?: {
    readonly plugins?: {
      readonly hermesBots?: { readonly waiting?: { readonly reasons?: Record<string, string> } }
    }
  }
}
const bundles = readdirSync(LOCALES)
  .filter(name => name.endsWith('.json') && !name.startsWith('_'))
  .map(
    name => (JSON.parse(readFileSync(join(LOCALES, name), 'utf8')) as Bundle).messages?.plugins?.hermesBots,
  )
  .map(bots => bots?.waiting?.reasons)
  .filter((reasons): reasons is Record<string, string> => reasons !== undefined)

test('a failure reads in plain words in every locale, never as the raw reason code', () => {
  expect(bundles.length).toBeGreaterThan(5)
  for (const reasons of bundles) {
    const words = reasons as Parameters<typeof failureReason>[2]
    for (const code of [
      'provider_auth_or_access',
      'runtime_offline',
      'some_future_code',
      'constructor',
      null,
    ])
      expect(failureReason(code, null, words)).not.toMatch(/_/)
    expect(failureReason('some_future_code', null, words)).toBe(words.unknown)
    // An unclassified failure shows what the teammate actually saw.
    expect(failureReason('unknown', 'Connection error.', words)).toBe('Connection error.')
    expect(failureReason('provider_auth_or_access', 'HTTP 401', words)).toBe(words.provider_auth_or_access)
  }
})

const unit = (age: string) => 'smhd'.indexOf(age.slice(-1))

test('an age counts up through seconds, minutes, hours and days and never below zero', () => {
  holds(
    fc.property(fc.nat(10 ** 9), fc.nat(10 ** 7), fc.nat(10 ** 7), (since, a, b) => {
      const [early, late] = [
        compactAge(since, (since + Math.min(a, b)) * 1000),
        compactAge(since, (since + Math.max(a, b)) * 1000),
      ]
      expect(
        unit(late) > unit(early) || (unit(late) === unit(early) && parseInt(late) >= parseInt(early)),
      ).toBe(true)
      expect(compactAge(since, (since - 5) * 1000)).toBe('0s')
    }),
    300,
  )
})

test("the strip belongs only to the profile's own Bot Chat", () => {
  const chat = newSessionId()
  expect(isOwnBotChat(chat, chat)).toBe(true)
  expect(isOwnBotChat(chat, newSessionId())).toBe(false)
  expect(isOwnBotChat(null, chat)).toBe(false)
  expect(isOwnBotChat(undefined, chat)).toBe(false)
})

test('a failed poll keeps the last rows; only a missing method means no strip (main 4b4f87920d)', () => {
  expect(pollFailure(new RpcError('method_not_found', 'Method not found'))).toBe('no-strip')
  for (const error of [
    new RpcError('disconnected', 'gone'),
    new RpcError('internal', 'db'),
    new Error('timed out'),
  ])
    expect(pollFailure(error)).toBe('stale')
})

test('Open never resolves to the sender, and waits for a teammate the roster has not caught up with (main b210b45834)', () => {
  const profiles = [{ name: 'alice' }, { name: 'scribe' }]
  expect(teammateFor(profiles, 'alice', { target: 'scribe' })).toBe(profiles[1] ?? null)
  expect(teammateFor(profiles, 'alice', { target: 'alice' })).toBeNull()
  expect(teammateFor(profiles, 'alice', { target: 'newcomer' })).toBeNull()
  expect(teammateFor(undefined, 'alice', { target: 'scribe' })).toBeNull()
})
