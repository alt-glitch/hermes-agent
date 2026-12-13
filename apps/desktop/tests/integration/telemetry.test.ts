/** The main process's shared-metrics record on real files: the startup claim, and renderer crashes
 * kept only for a window whose profile collects, drained by that profile with take/ack. */
import { afterAll, expect, test } from 'bun:test'
import { readFileSync, rmSync } from 'node:fs'
import { join } from 'node:path'

import { CRASH_FILE, crashReason, MAX_CRASHES, Telemetry } from '../../main/telemetry.ts'
import { scratch } from './fixtures/workspace.ts'

const root = scratch('telemetry')
afterAll(() => rmSync(root, { recursive: true, force: true }))

test('the startup time is handed out once per launch', () => {
  const telemetry = new Telemetry(join(root, 'claim'), () => 2.4)
  expect(telemetry.claimStartup()).toBe(2400)
  expect(telemetry.claimStartup()).toBeNull()
})

test("a crash is kept only for a collecting window's profile, never with the name, and drained once", () => {
  const dir = join(root, 'crash')
  const telemetry = new Telemetry(dir)
  telemetry.rendererGone(1, 'crashed') // window 1 has not said it collects
  expect(telemetry.take(1)).toBeNull()
  telemetry.setEnabled(1, 'alpha', true)
  telemetry.setEnabled(2, 'beta', true)
  telemetry.rendererGone(1, 'crashed')
  telemetry.rendererGone(1, 'oom')
  telemetry.rendererGone(1, 'clean-exit') // a normal shutdown is not a crash
  telemetry.rendererGone(2, 'launch-failed')
  expect(readFileSync(join(dir, CRASH_FILE), 'utf8')).not.toContain('alpha')
  expect(telemetry.take(2)).toEqual({ reasons: ['other'] }) // beta sees only its own
  expect(telemetry.take(1)).toEqual({ reasons: ['crash', 'oom'] })
  telemetry.ack(1, false) // not sent: kept for the next attach
  expect(telemetry.take(1)).toEqual({ reasons: ['crash', 'oom'] })
  telemetry.rendererGone(1, 'killed') // recorded while the take was out
  telemetry.ack(1, true)
  expect(telemetry.take(1)).toEqual({ reasons: ['killed'] })
  telemetry.setEnabled(1, 'alpha', false) // off drops that profile's records only
  telemetry.setEnabled(1, 'alpha', true)
  expect(telemetry.take(1)).toBeNull()
  telemetry.ack(2, true)
  expect(telemetry.take(2)).toBeNull()
})

test('at most twenty crashes wait, and electron reasons map onto main’s four', () => {
  const telemetry = new Telemetry(join(root, 'cap'))
  telemetry.setEnabled(7, 'gamma', true)
  for (let index = 0; index < MAX_CRASHES + 5; index += 1) telemetry.rendererGone(7, 'crashed')
  expect(telemetry.take(7)?.reasons.length).toBe(MAX_CRASHES)
  expect(['crashed', 'oom', 'killed', 'integrity-failure'].map(crashReason)).toEqual([
    'crash',
    'oom',
    'killed',
    'other',
  ])
})
