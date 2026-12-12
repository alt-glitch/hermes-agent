import { expect, test } from 'bun:test'
import { newSessionId } from '@hermes/wire'
import fc from 'fast-check'

import { activityTracker } from '../../bots/activity'
import { holds } from './support/holds'

const session = newSessionId()
const tip = newSessionId()
const message = (stamp: number, preview: string) => ({ session, tip, last_active_at: stamp, preview })
const background = { kind: 'new-chat' } as const
const owner = { connection: 'local', profile: 'work' }

test('notifications skip initial history, repeated previews, stale observations and withdrawn activity', () => {
  const observe = activityTracker(owner, 'default')
  expect(observe(message(50, 'history'), background)).toBe(false)
  expect(observe(message(60, 'history'), background)).toBe(false)
  expect(observe(message(70, 'delivered'), background)).toBe(true)
  expect(observe(message(20, 'earlier'), background)).toBe(false)
  expect(observe(message(80, 'delivered'), background)).toBe(false)
  expect(observe(message(90, ''), background)).toBe(false)
  expect(observe(message(100, 'next'), background)).toBe(true)
})

test('a focused root or compressed tip suppresses notifications only on the owning profile and machine', () => {
  const observe = activityTracker(owner, 'default')
  const focus = { kind: 'session', session, owner } as const
  expect(observe(message(1, 'history'), background)).toBe(false)
  expect(observe(message(2, 'root'), focus)).toBe(false)
  expect(observe(message(3, 'tip'), { ...focus, session: tip })).toBe(false)
  expect(observe(message(4, 'tip'), background)).toBe(false)
  expect(observe(message(5, 'local default'), { ...focus, owner: null })).toBe(true)
  expect(observe(message(6, 'remote work'), { ...focus, owner: { ...owner, connection: 'remote' } })).toBe(
    true,
  )
  expect(observe(message(7, 'other'), { ...focus, session: newSessionId() })).toBe(true)
  const home = activityTracker(owner, 'work')
  expect(home(message(1, 'history'), background)).toBe(false)
  expect(home(message(2, 'visible'), { ...focus, owner: null })).toBe(false)
})

test('a delayed reply never rolls back the notification watermark', () => {
  holds(
    fc.property(fc.array(fc.integer({ min: 1, max: 500 }), { minLength: 1 }), stamps => {
      const observe = activityTracker(owner, 'default')
      expect(observe(message(0, ''), background)).toBe(false)
      let mark = 0
      for (const stamp of stamps) {
        expect(observe(message(stamp, String(stamp)), background)).toBe(stamp > mark)
        mark = Math.max(stamp, mark)
      }
    }),
    80,
  )
})
