/**
 * The update marker against real processes: a live owner holds, a dead one does not, a pid whose
 * process was created after the marker (a reused pid) does not, and a marker without an identity
 * goes stale after 20 minutes, as `main` judges its v1 markers. The marker written the way the
 * rewrite's `hermes update` writes it (`ct:` = when it wrote the marker, after the process started)
 * holds too.
 */

import { afterAll, expect, test } from 'bun:test'
import { spawn } from 'node:child_process'
import { mkdirSync, mkdtempSync, rmSync, utimesSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import {
  creationTime,
  MARKER,
  ownerAlive,
  readMarker,
  systemProbe,
  UpdateGate,
} from '../../main/updates/hold.ts'

const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'
mkdirSync(TMP, { recursive: true })
const root = mkdtempSync(join(TMP, 'hold-'))
const owner = spawn('sleep', ['600'], { stdio: 'ignore' })
afterAll(() => {
  owner.kill('SIGKILL')
  rmSync(root, { recursive: true, force: true })
})
const probe = systemProbe('linux')
const alive = (): boolean => {
  const marker = readMarker(root)
  if (marker === null) throw new Error('no marker')
  return ownerAlive(marker, probe)
}
const write = (text: string): void => writeFileSync(join(root, MARKER), text)

test('a live owner holds; a dead one, a reused pid and a stale anonymous marker do not', async () => {
  const pid = owner.pid ?? -1
  const created = creationTime(pid, 'linux')
  expect(created).not.toBeNull()
  // `main`'s writer: ct is the owner's creation time.
  write(`${pid}\n2026-12-11T00:00:00Z\nct:${(created ?? 0).toFixed(3)}\n`)
  expect(alive()).toBe(true)
  // The rewrite's writer: ct is when it wrote the marker, after its process started.
  write(`${pid}\n2026-12-11T00:00:00Z\nct:${((created ?? 0) + 5).toFixed(3)}\n`)
  expect(alive()).toBe(true)
  // The recorded owner was created long before this process: the pid was reused.
  write(`${pid}\n2026-12-11T00:00:00Z\nct:${((created ?? 0) - 100).toFixed(3)}\n`)
  expect(alive()).toBe(false)
  // No identity: live while young, stale after 20 minutes.
  write(`${pid}\n2026-12-11T00:00:00Z\n`)
  expect(alive()).toBe(true)
  const old = new Date(Date.now() - 21 * 60_000)
  utimesSync(join(root, MARKER), old, old)
  expect(alive()).toBe(false)
  write('not a pid\n')
  expect(readMarker(root)).toBeNull()
})

test('the gate holds while the owner lives, goes on when it exits, and on Start anyway', async () => {
  const pid = owner.pid ?? -1
  write(`${pid}\n2026-12-11T00:00:00Z\nct:${(creationTime(pid, 'linux') ?? 0).toFixed(3)}\n`)
  const logged: string[] = []
  const gate = new UpdateGate(root, probe, line => logged.push(line))
  const holds: { pid: number; message: string }[] = []
  let passed = false
  const waiting = gate.wait(hold => holds.push(hold)).then(() => (passed = true))
  await Bun.sleep(1500)
  expect(passed).toBe(false)
  expect(holds[0]?.message).toBe(
    `An update is still finishing (process ${pid}) — Hermes will start automatically when it completes…`,
  )
  // A click on a hold that is not the one holding now (another update's process) is refused.
  expect(gate.startAnyway(pid + 1)).toBe(false)
  expect(passed).toBe(false)
  expect(gate.startAnyway(pid)).toBe(true)
  await waiting
  expect(logged).toEqual([
    `Start anyway refused: the update shown (process ${pid + 1}) is not the one holding now (process ${pid}).`,
    expect.stringContaining('USER OVERRIDE'),
  ])

  // A fresh wait on the same marker after Start anyway does not hold again.
  await gate.wait(() => undefined)

  // A new update (another marker) holds until its owner exits.
  const second = spawn('sleep', ['600'], { stdio: 'ignore' })
  const spid = second.pid ?? -1
  await Bun.sleep(100)
  write(`${spid}\n2026-12-11T00:00:00Z\nct:${(creationTime(spid, 'linux') ?? 0).toFixed(3)}\n`)
  let done = false
  const next = gate.wait(() => undefined).then(() => (done = true))
  await Bun.sleep(1200)
  expect(done).toBe(false)
  second.kill('SIGKILL')
  await next
  expect(done).toBe(true)
}, 20_000)
