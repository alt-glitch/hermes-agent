/**
 * Minimize to tray against a tray host: a private session bus with a stand-in StatusNotifier
 * watcher (`fixture/tray-watcher.py`), as a KDE or XFCE panel provides. Turning the setting on
 * shows a tray icon; closing the main window then hides it and Hermes keeps running; quitting
 * still quits; a restart keeps the choice and the icon.
 */

import { afterEach, beforeEach, expect, test } from 'bun:test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import type { TrayStatus } from '@hermes/desktop-ipc'
import { App, Driver, stopStandins, TMP, until } from './harness.ts'
import { startTrayHost, type TrayHost } from './fixture/tray-host.ts'

let host: TrayHost

beforeEach(async () => {
  host = await startTrayHost(TMP)
})

afterEach(() => host?.stop())

const visibility = (d: Driver): Promise<string> => d.page.eval<string>('document.visibilityState')

test('closing the window hides it to the tray, quit still quits, and a restart keeps the choice', async () => {
  const env = { DBUS_SESSION_BUS_ADDRESS: host.address }
  const first = await App.launch({ env })
  let second: App | null = null
  try {
    const d = new Driver(first, await first.firstPage())
    expect(await d.invoke<TrayStatus>('tray.status')).toEqual({ enabled: false, available: false })
    // Writes at once while the host check runs: one icon, not several (every settings write
    // re-applies the tray, and each overlapping enable used to see no icon yet).
    const [answer] = await Promise.all([
      d.invoke<TrayStatus>('tray.set', { enabled: true }),
      d.invoke<TrayStatus>('tray.set', { enabled: true }),
      d.invoke('settings.set', { minimizeToTray: true }),
      d.invoke('settings.set', { minimizeToTray: true, zoomLevel: 0 }),
    ])
    expect(answer).toEqual({ enabled: true, available: true })
    expect(await d.pushes('tray.changed')).toContainEqual({ enabled: true, available: true })
    expect(JSON.parse(readFileSync(join(first.userData, 'minimize-to-tray.json'), 'utf8'))).toEqual({
      enabled: true,
    })
    expect((await d.invoke<{ minimizeToTray: boolean }>('settings.get')).minimizeToTray).toBe(true)

    expect(await visibility(d)).toBe('visible')
    await d.send('window.control', { action: 'close' })
    await until(async () => ((await visibility(d)) === 'hidden' ? true : null), 5000, 'the window hidden')
    // Still running, and still answering, with no window on screen.
    expect(first.process.exitCode).toBeNull()
    expect(await d.invoke<TrayStatus>('tray.status')).toEqual({ enabled: true, available: true })

    await d.send('app.quit')
    expect(await first.exited).toBe(0)

    second = await App.launch({ dir: first.dir, env })
    const again = new Driver(second, await second.firstPage())
    expect((await again.invoke<{ minimizeToTray: boolean }>('settings.get')).minimizeToTray).toBe(true)
    expect(
      await until(
        async () => {
          const status = await again.invoke<TrayStatus>('tray.status')
          return status.available ? status : null
        },
        10_000,
        'the tray restored on launch',
      ),
    ).toEqual({ enabled: true, available: true })

    // Off again: closing quits as on any Linux desktop, and the choice is stored off.
    expect(await again.invoke<TrayStatus>('tray.set', { enabled: false })).toMatchObject({ enabled: false })
    await again.send('window.control', { action: 'close' })
    expect(await second.exited).toBe(0)
    expect(JSON.parse(readFileSync(join(first.userData, 'minimize-to-tray.json'), 'utf8'))).toEqual({
      enabled: false,
    })
  } finally {
    await first.kill()
    await second?.kill()
    stopStandins(first.dir)
  }
  // One icon per launch: the first launch's concurrent writes registered a single item.
  expect(host.registrations()).toBe(2)
}, 60_000)

test('when the tray host goes away, a hidden window comes back and Close quits again', async () => {
  const app = await App.launch({ env: { DBUS_SESSION_BUS_ADDRESS: host.address } })
  try {
    const d = new Driver(app, await app.firstPage())
    expect(await d.invoke<TrayStatus>('tray.set', { enabled: true })).toEqual({
      enabled: true,
      available: true,
    })
    await d.send('window.control', { action: 'close' })
    await until(async () => ((await visibility(d)) === 'hidden' ? true : null), 5000, 'the window hidden')
    host.leave()
    await until(async () => ((await visibility(d)) === 'visible' ? true : null), 5000, 'the window back')
    expect(await d.invoke<TrayStatus>('tray.status')).toEqual({ enabled: true, available: false })
    expect(await d.pushes('tray.changed')).toContainEqual({ enabled: true, available: false })
    // The choice stays on (main keeps it too); with no icon, Close is an ordinary close.
    await d.send('window.control', { action: 'close' })
    expect(await app.exited).toBe(0)
    expect(JSON.parse(readFileSync(join(app.userData, 'minimize-to-tray.json'), 'utf8'))).toEqual({
      enabled: true,
    })
  } finally {
    await app.kill()
    stopStandins(app.dir)
  }
}, 60_000)
