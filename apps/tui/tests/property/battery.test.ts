/**
 * The battery read-out's reading (main's useBatteryPoll): asked for when the read-out turns on and every 30 s while
 * it stays on; a failed read keeps the last good one; off forgets it and stops asking; `/battery status` reads now
 * whether or not it is on.
 */

import { expect, test } from 'bun:test'
import type { Battery, WireClient } from '@hermes/wire'
import { BATTERY_POLL_MS, BatteryWatch } from '../../src/run/battery'

const settle = () => new Promise(resolve => setTimeout(resolve, 0))

function rig(answers: (Battery | Error)[]) {
  let asked = 0
  let renders = 0
  const ticks: (() => void)[] = []
  const client = {
    call: async (method: string) => {
      expect(method).toBe('system.battery')
      const answer = answers[Math.min(asked, answers.length - 1)]
      asked += 1
      if (answer instanceof Error || answer === undefined) throw answer ?? new Error('no answer')
      return answer
    },
  } as unknown as WireClient
  const every = (f: () => void, ms: number) => {
    expect(ms).toBe(BATTERY_POLL_MS)
    ticks.push(f)
    return () => ticks.splice(ticks.indexOf(f), 1)
  }
  const watch = new BatteryWatch(
    () => client,
    () => (renders += 1),
    every,
  )
  return { watch, ticks, asked: () => asked, renders: () => renders }
}

const at = (percent: number | null, available = true): Battery => ({
  available,
  percent,
  plugged: false,
  category: 'good',
})

test('on: read at once and on each tick; a failed read keeps the last good one; off forgets and stops', async () => {
  const r = rig([at(80), new Error('backend restarting'), at(79)])
  expect(r.watch.shown()).toBeNull()
  r.watch.enable(true)
  await settle()
  expect(r.watch.shown()?.percent).toBe(80)
  r.ticks[0]?.()
  await settle()
  expect(r.watch.shown()?.percent).toBe(80)
  r.ticks[0]?.()
  await settle()
  expect(r.watch.shown()?.percent).toBe(79)
  expect(r.renders()).toBe(2)
  r.watch.enable(true) // already on: no second clock
  expect(r.ticks.length).toBe(1)
  r.watch.enable(false)
  expect(r.watch.shown()).toBeNull()
  expect(r.ticks.length).toBe(0)
})

test('no battery or no percent shows nothing; a status read while off answers without turning it on', async () => {
  const r = rig([at(null, false)])
  expect((await r.watch.read())?.available).toBe(false)
  expect(r.watch.shown()).toBeNull()
  expect(r.ticks.length).toBe(0)
  r.watch.enable(true)
  await settle()
  expect(r.watch.shown()).toBeNull()
  const p = rig([at(null)])
  p.watch.enable(true)
  await settle()
  expect(p.watch.shown()).toBeNull()
})
