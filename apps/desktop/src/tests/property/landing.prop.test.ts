/** A newcomer's landing: the greeting's moment, the finished-task count and the check-in (main
 *  store/starter-ideas.test.ts, store/check-in.test.ts), over generated ledgers and runs of chats. */
import { expect, test } from 'bun:test'
import fc from 'fast-check'

import { considerSplashes } from '../../onboarding/guidance'
import {
  AWAY_AFTER_MS,
  checkInDue,
  checkInMark,
  finishedChats,
  landingMoment,
  withCheckIn,
  withFinishedChat,
} from '../../onboarding/landing'

const NEWCOMER = considerSplashes('{}', 'fresh').ledger ?? '{}'
const RETURNING = considerSplashes('{}', 'existing').ledger ?? '{}'
const finish = (raw: string, chat: string): string => withFinishedChat(raw, chat) ?? raw

test('the count moves once per chat, up to two, and only for a newcomer', () => {
  fc.assert(
    fc.property(fc.array(fc.constantFrom('a', 'b', 'c', 'd', ''), { maxLength: 10 }), chats => {
      const raw = chats.reduce(finish, NEWCOMER)
      const distinct = new Set(chats.filter(Boolean))
      expect(finishedChats(raw)).toBe(Math.min(2, distinct.size))
      // Someone who used Hermes before has nothing counted.
      expect(finishedChats(chats.reduce(finish, RETURNING))).toBe(0)
    }),
  )
})

test('the greeting: first before any task, back after one, away after thirty still days', () => {
  const now = 100 * AWAY_AFTER_MS
  expect(landingMoment(NEWCOMER, null, now)).toBe('first')
  expect(landingMoment(RETURNING, null, now)).toBeNull()
  const one = finish(NEWCOMER, 'a')
  expect(landingMoment(one, now - 1000, now)).toBe('back')
  expect(landingMoment(one, now - AWAY_AFTER_MS, now)).toBe('away')
  // A task finishing makes its chat the newest: the landing settles back.
  expect(landingMoment(finish(one, 'b'), now, now)).toBe('back')
  // The newest activity is unknown with no chats: never away.
  expect(landingMoment(one, null, now)).toBe('back')
})

test('the check-in is due after two finished-task chats, not one, and never for a returning user', () => {
  const one = finish(NEWCOMER, 'a')
  const two = finish(one, 'b')
  expect(checkInDue(one, false)).toBe(false)
  expect(checkInDue(two, false)).toBe(true)
  expect(checkInDue(finish(finish(RETURNING, 'a'), 'b'), false)).toBe(false)
})

test('an answer retires it for good; Dismiss puts it in the tray until answered', () => {
  const two = finish(finish(NEWCOMER, 'a'), 'b')
  const answered = withCheckIn(two, 'answered') ?? two
  expect(checkInDue(answered, false)).toBe(false)
  expect(checkInMark(answered)).toBe('answered')
  // Dismiss never downgrades an answer (the tray never offers an answered check-in).
  expect(withCheckIn(answered, 'dismissed')).toBeNull()
  const dismissed = withCheckIn(two, 'dismissed') ?? two
  expect(checkInMark(dismissed)).toBe('dismissed')
  expect(checkInDue(dismissed, false)).toBe(false)
  // Brought back from the tray, it is due in this window until answered.
  expect(checkInDue(dismissed, true)).toBe(true)
  expect(checkInMark(withCheckIn(dismissed, 'answered') ?? dismissed)).toBe('answered')
})

test('every write keeps the other topics', () => {
  fc.assert(
    fc.property(fc.constantFrom('deferred', 'cleared'), fc.constantFrom('a', 'b'), (offer, chat) => {
      const start = JSON.stringify({ ...JSON.parse(NEWCOMER), usageStatsOffer: offer })
      const counted = withFinishedChat(start, chat) ?? start
      const marked = withCheckIn(counted, 'dismissed') ?? counted
      expect(JSON.parse(marked)).toMatchObject({ usageStatsOffer: offer, renameSplash: 'not_applicable' })
    }),
  )
})
