/** The usage-stats offer's place and the Desktop's metric journals, over generated inputs. */
import { expect, test } from 'bun:test'
import fc from 'fast-check'

import type { Route } from '../../app/routes'
import { LEDGER_KEY, offerMark, offerPlace, withMark } from '../../telemetry/consent'
import { addToJournal, areaOf, frameBucket, readJournal, utcDay } from '../../telemetry/reports'

const page = (name: string, query: Record<string, string> = {}): Route =>
  ({ kind: 'page', page: name, query }) as Route

const consent = fc.option(
  fc.record({ enabled: fc.boolean(), send: fc.boolean(), decided: fc.boolean(), reask: fc.boolean() }),
  { nil: null },
)
const mark = fc.constantFrom('deferred' as const, 'cleared' as const, null)

test('the offer shows only while undecided: card with no mark, tray once put away, nowhere once cleared', () => {
  fc.assert(
    fc.property(consent, mark, (answer, placed) => {
      const place = offerPlace(answer, placed)
      if (answer?.decided !== false) expect(place).toBeNull()
      else expect(place).toBe(placed === null ? 'card' : placed === 'deferred' ? 'tray' : null)
    }),
  )
})

/** main store/guidance-ledger.ts TOPIC_MARKS: what its sanitize keeps of each topic. */
const TOPIC_MARKS: Readonly<Record<string, readonly string[]>> = {
  renameSplash: ['not_applicable', 'seen'],
  firstTimeSplash: ['not_applicable', 'seen'],
  starterIdeas: ['hidden', 'wanted'],
  checkIn: ['answered', 'dismissed'],
  developerViewOffer: ['accepted', 'declined'],
}

test("setting the offer's mark keeps every other topic's mark; anything main's sanitize drops is dropped", () => {
  const value = fc.oneof(fc.constantFrom(...Object.values(TOPIC_MARKS).flat()), fc.string())
  fc.assert(
    fc.property(
      fc.dictionary(fc.constantFrom(...Object.keys(TOPIC_MARKS), 'other'), value),
      fc.constantFrom('deferred' as const, 'cleared' as const),
      (ledger, next) => {
        const written = withMark(JSON.stringify(ledger), next)
        expect(offerMark({ [LEDGER_KEY]: written })).toBe(next)
        const kept = Object.entries(ledger).filter(([topic, stored]) => TOPIC_MARKS[topic]?.includes(stored))
        expect(JSON.parse(written)).toEqual({ ...Object.fromEntries(kept), usageStatsOffer: next })
      },
    ),
  )
  expect(offerMark({ [LEDGER_KEY]: 'not json' })).toBeNull()
  expect(offerMark({ [LEDGER_KEY]: '{"usageStatsOffer":"seen"}' })).toBeNull()
})

test("a frame lands in main's bucket and a sub-50 ms frame is not a long frame", () => {
  fc.assert(
    fc.property(fc.double({ min: 0, max: 60_000, noNaN: true }), duration => {
      const bucket = frameBucket(duration)
      if (duration < 50) expect(bucket).toBeNull()
      else if (duration < 100) expect(bucket).toBe('50ms_to_100ms')
      else if (duration < 250) expect(bucket).toBe('100ms_to_250ms')
      else if (duration < 1000) expect(bucket).toBe('250ms_to_1s')
      else if (duration < 5000) expect(bucket).toBe('1s_to_5s')
      else expect(bucket).toBe('gte_5s')
    }),
  )
})

test('the frame journal counts every frame of the last week once and survives being read back', () => {
  fc.assert(
    fc.property(
      fc.array(fc.tuple(fc.integer({ min: 0, max: 20 }), fc.double({ min: 50, max: 9000, noNaN: true })), {
        maxLength: 60,
      }),
      unsorted => {
        const events = unsorted.toSorted((a, b) => a[0] - b[0])
        const start = Date.parse('2026-12-01T00:00:00Z')
        let journal = readJournal(null)
        for (const [offset, duration] of events) {
          const day = utcDay(start + offset * 86_400_000)
          const bucket = frameBucket(duration)
          if (bucket !== null) journal = readJournal(JSON.stringify(addToJournal(journal, day, { bucket })))
        }
        const last = events.at(-1)?.[0] ?? 0
        const counted = Object.values(journal).reduce(
          (sum, day) => sum + Object.values(day.frames).reduce((a, b) => a + (b ?? 0), 0),
          0,
        )
        expect(counted).toBe(events.filter(([offset]) => offset >= last - 7).length)
        expect(Object.keys(journal).every(day => day >= utcDay(start + (last - 7) * 86_400_000))).toBe(true)
      },
    ),
  )
})

test("a page maps to main's area, settings tabs to their settings area, and an unknown place to none", () => {
  expect(areaOf(page('kanban'))).toBe('kanban')
  expect(areaOf(page('settings', { tab: 'config:chat' }))).toBe('settings_config_chat')
  expect(areaOf(page('settings', { tab: 'something-new' }))).toBe('settings_other')
  expect(areaOf(page('settings'))).toBeNull()
  expect(areaOf(page('inbox'))).toBeNull()
  expect(areaOf({ kind: 'extension', path: '/plugins/a/b' })).toBe('extension_page')
  expect(areaOf({ kind: 'new-chat' })).toBeNull()
})
