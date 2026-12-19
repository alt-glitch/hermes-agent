/**
 * A desktop opened while `hermes update` replaces this computer's Hermes: the local backend is not
 * started on the install being swapped. The boot status says why in `main`'s words and the app
 * connects by itself once the update's process is gone; "Start anyway" connects at once and is
 * logged. The marker is never touched by the app.
 */

import { afterEach, expect, test } from 'bun:test'
import { spawn, type ChildProcess } from 'node:child_process'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { creationTime } from '../../main/updates/hold.ts'
import { App, Driver, stopStandins, until } from './harness.ts'

const cleanups: (() => Promise<void> | void)[] = []
afterEach(async () => {
  for (const cleanup of cleanups.splice(0)) await cleanup()
})

async function heldApp(): Promise<{ d: Driver; owner: ChildProcess; marker: string }> {
  const owner = spawn('sleep', ['600'], { stdio: 'ignore' })
  await Bun.sleep(100)
  const pid = owner.pid ?? -1
  let marker = ''
  const app = await App.launch({
    prepare: home => {
      marker = join(home, '.hermes-update-in-progress')
      writeFileSync(
        marker,
        `${pid}\n2026-12-11T00:00:00Z\nct:${(creationTime(pid, 'linux') ?? 0).toFixed(3)}\n`,
      )
    },
  })
  cleanups.push(
    () => void owner.kill('SIGKILL'),
    async () => {
      await app.kill()
      stopStandins(app.dir)
    },
  )
  const d = new Driver(app, await app.firstPage())
  await d.page.eval(`window.connecting = window.hermes.invoke('backend.connect', {}); true`)
  return { d, owner, marker }
}

const held = (d: Driver): Promise<{ message: string; pid: number }> =>
  until(
    async () =>
      (
        (await d.pushes('backend.changed')) as {
          state: string
          hold?: { message: string; pid: number }
        }[]
      ).find(s => s.state === 'held')?.hold,
    10_000,
    'the held status',
  )

test('the app waits for a running update and connects when it ends', async () => {
  const { d, owner, marker } = await heldApp()
  const hold = await held(d)
  expect(hold.message).toBe(
    `An update is still finishing (process ${owner.pid}) — Hermes will start automatically when it completes…`,
  )
  expect(await d.invoke<{ state: string }>('backend.status')).toMatchObject({ state: 'held' })
  owner.kill('SIGKILL')
  const result = await d.page.eval<{ ok: boolean }>('window.connecting')
  expect(result.ok).toBe(true)
  expect(existsSync(marker)).toBe(true)
}, 60_000)

test('Start anyway connects over a running update and is logged', async () => {
  const { d, owner } = await heldApp()
  await held(d)
  expect(await d.invoke('backend.startAnyway', { pid: (owner.pid ?? 0) + 1 })).toBe(false)
  expect(await d.invoke('backend.startAnyway', { pid: owner.pid })).toBe(true)
  expect((await d.page.eval<{ ok: boolean }>('window.connecting')).ok).toBe(true)
  const log = join(d.app.home, 'logs', 'desktop.log')
  await until(
    () => (readFileSync(log, 'utf8').includes('USER OVERRIDE') ? true : null),
    5000,
    'the logged override',
  )
}, 60_000)
