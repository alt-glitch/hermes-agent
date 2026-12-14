/** The first launch's guide (main lib/existing-user.ts, store/rename-splash.ts, store/first-time-splash.ts),
 *  over generated machines and guidance ledgers. */
import { expect, test } from 'bun:test'
import fc from 'fast-check'

import { firstSplash, verdictOf } from '../../onboarding/first-splash'

const evidence = fc.record({ chats: fc.nat(5), agents: fc.integer({ min: 1, max: 4 }), routines: fc.nat(3) })
const mark = fc.constantFrom('seen', 'not_applicable', 'other', undefined)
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

test('each guide opens at most once, and the first decision settles both topics for good', () => {
  fc.assert(
    fc.property(ledger, evidence, evidence, (start, first, later) => {
      const raw = JSON.stringify(start)
      const opened = firstSplash(raw, verdictOf(first))
      if (decided(start.renameSplash) && decided(start.firstTimeSplash)) expect(opened).toBeNull()
      if (opened === null) return
      expect(opened.guide).toBe(verdictOf(first) === 'existing' ? 'rename' : 'first-time')
      const after = JSON.parse(opened.ledger) as Record<string, unknown>
      // The other topics keep their marks (the usage-stats offer's included).
      expect(after['usageStatsOffer']).toBe(start.usageStatsOffer)
      expect(decided(after['renameSplash']) && decided(after['firstTimeSplash'])).toBe(true)
      // A newcomer's later chats never make them an "existing" user: nothing opens again.
      expect(firstSplash(opened.ledger, verdictOf(later))).toBeNull()
    }),
  )
})

test('an unreadable ledger is a first launch', () => {
  expect(firstSplash('not json', 'fresh')?.guide).toBe('first-time')
  expect(firstSplash(undefined, 'existing')?.guide).toBe('rename')
})
