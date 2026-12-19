/**
 * The battery read-out's reading (main's useBatteryPoll): asked for when the read-out turns on and again once 30 s
 * have passed while it stays on; a failed read keeps the last good one; off forgets it and stops asking;
 * `/statusbar battery status` reads now whether or not it is on.
 */

import { expect, test } from 'bun:test'
import type { Battery, WireClient } from '@hermes/wire'
import { BATTERY_POLL_MS, BatteryWatch } from '../../src/run/battery'

function rig(answers: (Battery | Error)[]) {
  let asked = 0
  let renders = 0
  const client = {
    call: async (method: string) => {
      expect(method).toBe('system.battery')
      const answer = answers[Math.min(asked, answers.length - 1)]
      asked += 1
      if (answer instanceof Error || answer === undefined) throw answer ?? new Error('no answer')
      return answer
    },
  } as unknown as WireClient
  const watch = new BatteryWatch(
    () => client,
    () => (renders += 1),
  )
  return { watch, asked: () => asked, renders: () => renders }
}

const at = (percent: number | null, available = true): Battery => ({
  available,
  percent,
  plugged: false,
  category: 'good',
})

test('on: read at once, then once 30 s have passed; a failed read keeps the last good one; off forgets', async () => {
  const r = rig([at(80), new Error('backend restarting'), at(79)])
  expect(r.watch.shown()).toBeNull()
  await r.watch.enable(true, 0)
  expect(r.watch.shown()?.percent).toBe(80)
  await r.watch.tick(BATTERY_POLL_MS - 1)
  expect(r.asked()).toBe(1)
  await r.watch.tick(BATTERY_POLL_MS)
  expect(r.asked()).toBe(2)
  expect(r.watch.shown()?.percent).toBe(80)
  await r.watch.tick(2 * BATTERY_POLL_MS)
  expect(r.watch.shown()?.percent).toBe(79)
  expect(r.renders()).toBe(2)
  await r.watch.enable(true, 2 * BATTERY_POLL_MS + 1) // already on: no extra read
  expect(r.asked()).toBe(3)
  await r.watch.enable(false)
  expect(r.watch.shown()).toBeNull()
  await r.watch.tick(10 * BATTERY_POLL_MS)
  expect(r.asked()).toBe(3)
})

test('no battery or no percent shows nothing; a status read while off answers without turning it on', async () => {
  const r = rig([at(null, false)])
  expect((await r.watch.read())?.available).toBe(false)
  expect(r.watch.shown()).toBeNull()
  await r.watch.tick(BATTERY_POLL_MS)
  expect(r.asked()).toBe(1)
  await r.watch.enable(true, 0)
  expect(r.watch.shown()).toBeNull()
  const p = rig([at(null)])
  await p.watch.enable(true, 0)
  expect(p.watch.shown()).toBeNull()
})
