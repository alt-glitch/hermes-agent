/**
 * Settings > About > Uninstall in the real app (`main/uninstall.ts`): the page asks for an uninstall,
 * the app hands it to a detached cleanup script and quits by itself; the script waits for the app to
 * be gone and only then runs `hermes uninstall` (here the stand-in, which records its arguments, its
 * Hermes home and whether the app was still running). With unsaved edits nothing starts.
 */

import { afterEach, expect, test } from 'bun:test'
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import type { UninstallResult } from '@hermes/desktop-ipc'
import { App, Driver, stopStandins, until } from './harness.ts'

let apps: App[] = []

afterEach(async () => {
  for (const app of apps) app.process.kill('SIGKILL')
  await Promise.all(apps.map(app => app.exited))
  for (const app of apps) stopStandins(app.dir)
  apps = []
})

test('an uninstall waits for the app to quit, then runs `hermes uninstall` in the app’s Hermes home', async () => {
  const app = await App.launch()
  apps.push(app)
  const d = new Driver(app, await app.firstPage())
  const standin = join(app.dir, 'standin')
  mkdirSync(standin, { recursive: true })
  writeFileSync(join(standin, 'app-pid'), String(app.process.pid))
  const records = (): string[] => readdirSync(standin).filter(name => name.startsWith('uninstall-'))

  // Unsaved edits: the app could not quit, so the cleanup must not start.
  await d.send('app.activeWork', { unsavedFiles: true })
  expect(await d.invoke<UninstallResult>('uninstall.run', { mode: 'gui' })).toMatchObject({
    ok: false,
    error: 'unsaved-edits',
  })
  await d.send('app.activeWork', { unsavedFiles: false })

  const result = await d.invoke<UninstallResult>('uninstall.run', { mode: 'gui' })
  if (!result.ok) throw new Error(`uninstall refused: ${result.message}`)
  // A tree run has no bundle of its own to remove.
  expect(result).toMatchObject({ mode: 'gui', willRemoveAppBundle: false })
  expect(await app.exited).toBe(0)

  const name = await until(async () => records()[0] ?? null, 40_000, 'the uninstall to run')
  expect(JSON.parse(readFileSync(join(standin, name), 'utf8'))).toEqual({
    args: ['uninstall', '--gui', '--yes'],
    home: app.home,
    appAlive: false,
  })
  expect(records()).toEqual([name])
  await until(
    async () => (existsSync(result.scriptPath) ? null : true),
    10_000,
    'the script to delete itself',
  )
}, 90_000)
