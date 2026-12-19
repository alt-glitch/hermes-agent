/**
 * One window plays each cue every window would play for the same event (`main/notify/ambient.ts`,
 * main's createAmbientClaimArbiter): over random claims from several windows on a moving clock, the
 * first claim of a key owns it, every claim within its hold is refused, and the next one after the
 * hold owns it again. A reply read aloud holds ten minutes, a cue a second (main #99717: a throttled
 * window behind the HUD claimed the reply late and read it a second time).
 */

import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { AmbientClaims, CUE_MS, SPEECH_MS } from '../../main/notify/ambient.ts'

const claim = fc.record({
  key: fc.constantFrom('speak:m1', 'speak:m2', 'sound:t1', 'sound:t2'),
  advance: fc.oneof(fc.nat(1500), fc.nat(15 * 60_000)),
})

test('the first claim within a hold owns the cue; the rest are refused', () => {
  fc.assert(
    fc.property(fc.array(claim, { maxLength: 60 }), claims => {
      let now = 0
      const claims_ = new AmbientClaims(() => now)
      const owned = new Map<string, number>()
      for (const { key, advance } of claims) {
        now += advance
        const hold = key.startsWith('speak:') ? SPEECH_MS : CUE_MS
        const last = owned.get(key)
        const expected = last === undefined || now - last >= hold
        expect(claims_.claim(key)).toBe(expected)
        if (expected) owned.set(key, now)
      }
    }),
  )
})

test('a reply claimed minutes later by a throttled window is not read again (#99717)', () => {
  let now = 0
  const claims = new AmbientClaims(() => now)
  expect(claims.claim('speak:m1')).toBe(true)
  now += 90_000
  expect(claims.claim('speak:m1')).toBe(false)
  expect(claims.claim('sound:t1')).toBe(true)
  now += CUE_MS
  expect(claims.claim('sound:t1')).toBe(true)
})
