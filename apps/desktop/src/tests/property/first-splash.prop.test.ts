/** The first launch's splash (main lib/existing-user.ts, store/rename-splash.ts, store/first-time-splash.ts
 *  and their tests), over generated machines, guidance ledgers and runs of launches. */
import { expect, test } from 'bun:test'
import fc from 'fast-check'

import {
  considerSplashes,
  reopenable,
  splashesSettled,
  verdictOf,
  withSplashMark,
  type Splash,
} from '../../onboarding/first-splash'

const evidence = fc.record({ chats: fc.nat(5), agents: fc.integer({ min: 1, max: 4 }), routines: fc.nat(3) })
const verdict = fc.constantFrom('existing' as const, 'fresh' as const)
const mark = fc.constantFrom('seen', 'not_applicable', 'other', 7, undefined)
const ledger = fc.record(
  { renameSplash: mark, firstTimeSplash: mark, usageStatsOffer: fc.constantFrom('deferred', 'cleared') },
  { requiredKeys: [] },
)

const decided = (value: unknown): boolean => value === 'seen' || value === 'not_applicable'

test('a chat, a second agent or a routine is prior use; nothing at all is a new install', () => {
  fc.assert(
    fc.property(evidence, found =>
      expect(verdictOf(found)).toBe(
        found.chats > 0 || found.agents > 1 || found.routines > 0 ? 'existing' : 'fresh',
      ),
    ),
  )
})

test('one look opens at most one splash, marks nothing seen, and keeps every decided mark and other topic', () => {
  fc.assert(
    fc.property(ledger, verdict, (start, said) => {
      const { open, ledger: next } = considerSplashes(JSON.stringify(start), said)
      const after = JSON.parse(next ?? JSON.stringify(start)) as Record<string, unknown>
      expect(after['usageStatsOffer']).toBe(start.usageStatsOffer)
      for (const topic of ['renameSplash', 'firstTimeSplash'] as const) {
        if (decided(start[topic])) expect(after[topic]).toBe(start[topic])
        else expect(after[topic] === 'seen').toBe(false)
      }
      // The rename splash is for prior use only; a splash with a mark never opens by itself.
      if (open === 'rename') expect(said).toBe('existing')
      if (open !== null)
        expect(decided(start[open === 'rename' ? 'renameSplash' : 'firstTimeSplash'])).toBe(false)
      if (decided(start.renameSplash) && decided(start.firstTimeSplash)) {
        expect(open).toBeNull()
        expect(next).toBeNull()
      }
    }),
  )
})

test('a new install gets the welcome and never the rename splash, even after it gains chats', () => {
  const first = considerSplashes('{}', 'fresh')
  expect(first.open).toBe('first-time')
  // Closed: seen for good; later chats make the verdict `existing`, and nothing opens.
  const closed = withSplashMark(first.ledger ?? '{}', 'first-time', 'seen')
  expect(considerSplashes(closed, 'existing')).toEqual({ open: null, ledger: null })
  // Left without closing it: the next launch, after a first chat, still welcomes the newcomer.
  expect(considerSplashes(first.ledger ?? '{}', 'existing').open).toBe('first-time')
})

test('someone who used Hermes before gets the rename splash, shown again until it is closed', () => {
  const first = considerSplashes('{}', 'existing')
  expect(first.open).toBe('rename')
  expect(JSON.parse(first.ledger ?? '{}')).toEqual({ firstTimeSplash: 'not_applicable' })
  expect(considerSplashes(first.ledger ?? '{}', 'existing').open).toBe('rename')
  const closed = withSplashMark(first.ledger ?? '{}', 'rename', 'seen')
  expect(splashesSettled(closed)).toBe(true)
  expect(considerSplashes(closed, 'existing').open).toBeNull()
})

const launch = fc.record({ verdict, close: fc.boolean() })

test('over any run of launches: one kind of splash per machine, and a closed splash never opens by itself', () => {
  fc.assert(
    fc.property(fc.array(launch, { minLength: 1, maxLength: 8 }), launches => {
      let raw: string | undefined
      const opened = new Set<Splash>()
      const closed = new Set<Splash>()
      for (const { verdict: said, close } of launches) {
        const { open, ledger: next } = considerSplashes(raw, said)
        raw = next ?? raw
        if (open === null) continue
        expect(closed.has(open)).toBe(false)
        opened.add(open)
        if (close) {
          raw = withSplashMark(raw, open, 'seen')
          closed.add(open)
        }
      }
      expect(opened.size).toBeLessThanOrEqual(1)
      // The first look decides which: `fresh` is the welcome for good.
      const [kind] = opened
      if (kind !== undefined) expect(kind).toBe(launches[0]?.verdict === 'fresh' ? 'first-time' : 'rename')
      // The tray offers exactly the splashes that were closed.
      for (const splash of ['rename', 'first-time'] as const)
        expect(reopenable(raw, splash)).toBe(closed.has(splash))
    }),
  )
})

test('an unreadable ledger is a first launch', () => {
  expect(considerSplashes('not json', 'fresh').open).toBe('first-time')
  expect(considerSplashes(undefined, 'existing').open).toBe('rename')
  expect(reopenable('not json', 'rename')).toBe(false)
})
