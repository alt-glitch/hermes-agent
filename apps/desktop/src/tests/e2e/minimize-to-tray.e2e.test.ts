/**
 * Settings > Appearance > Advanced, "Minimize to tray", in the real app: the switch stores the
 * choice for this device, says when the desktop has no tray, hides the window on Close when it
 * has one, and is still on after a restart.
 */
import { afterEach, beforeEach, expect, test } from 'bun:test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { startTrayHost, type TrayHost } from '../../../tests/e2e/fixture/tray-host'
import { until, World, type AppWindow } from './world'

let world: World
let host: TrayHost | null = null

beforeEach(async () => {
  world = await World.create([{ text: 'unused' }])
})

afterEach(() => {
  world?.close()
  host?.stop()
  host = null
})

const TITLE = 'Minimize to tray'
const SWITCH = `[role="switch"][aria-label="${TITLE}"]`
const DESC =
  'Minimize windows or close the main window to hide them in the system tray (menu bar on macOS) and keep Hermes running. Use Quit Hermes from the tray menu or Cmd+Q to exit. Off by default; applies only to this device.'
const UNAVAILABLE =
  'The system tray is unavailable. Windows will minimize and close normally. Turn this off and on to retry.'

const run = async (window: AppWindow, name: string, body: () => Promise<void>): Promise<void> => {
  try {
    await body()
  } catch (error) {
    await window.screenshot(`${world.dir}/${name}-fail.png`).catch(() => undefined)
    throw new Error(`${String(error)}\n${window.page.logs.join('\n')}\n${world.output.slice(-3000)}`, {
      cause: error,
    })
  } finally {
    window.close()
    window.process?.kill('SIGKILL')
  }
}

/** Opens Appearance and its Advanced rows, where main keeps the device's window settings. */
const openRow = async (window: AppWindow): Promise<void> => {
  await window.waitFor('document.documentElement.dataset.shell === "portal"', 'the portal shell')
  await window.eval('location.hash = "#/settings?tab=config:appearance"')
  await window.waitFor("!!document.querySelector('.s-disclosure summary')", 'the Advanced rows')
  await window.eval("document.querySelector('.s-disclosure').open = true")
  await window.waitFor(`!!document.querySelector(${JSON.stringify(SWITCH)})`, 'the tray switch')
}

const checked = (window: AppWindow): Promise<string | null> =>
  window.eval(`document.querySelector(${JSON.stringify(SWITCH)})?.getAttribute('aria-checked') ?? null`)

const description = (window: AppWindow): Promise<string | null> =>
  window.eval(
    `document.querySelector(${JSON.stringify(SWITCH)})?.closest('.s-row')?.querySelector('.s-row-desc')?.textContent ?? null`,
  )

const stored = (): unknown =>
  JSON.parse(readFileSync(join(world.userData, 'minimize-to-tray.json'), 'utf8')) as unknown

test('portal: with no tray on this desktop the switch says so, and the choice survives a restart', async () => {
  const first = await world.launch()
  await run(first, 'tray-none', async () => {
    await openRow(first)
    expect(await checked(first)).toBe('false')
    expect(await description(first)).toBe(DESC)
    await first.click(SWITCH)
    await first.waitFor(
      `document.querySelector(${JSON.stringify(SWITCH)})?.getAttribute('aria-checked') === 'true'`,
      'the switch on',
    )
    await until(
      async () => ((await description(first)) === UNAVAILABLE ? true : null),
      10_000,
      'the unavailable note',
    )
    expect(stored()).toEqual({ enabled: true })
  })
  const second = await world.launch()
  await run(second, 'tray-none-restart', async () => {
    await openRow(second)
    expect(await checked(second)).toBe('true')
    expect(await description(second)).toBe(UNAVAILABLE)
    // Off and on again retries, as the note says; off is stored too.
    await second.click(SWITCH)
    await second.waitFor(
      `document.querySelector(${JSON.stringify(SWITCH)})?.getAttribute('aria-checked') === 'false'`,
      'the switch off',
    )
    await until(() => (JSON.stringify(stored()) === '{"enabled":false}' ? true : null), 10_000, 'off stored')
    expect(await description(second)).toBe(DESC)
  })
}, 180_000)

test('portal: with a tray, turning it on and closing the window hides Hermes and keeps it running', async () => {
  host = await startTrayHost(world.dir)
  const app = await world.launch({ env: { DBUS_SESSION_BUS_ADDRESS: host.address } })
  await run(app, 'tray-host', async () => {
    await openRow(app)
    await app.click(SWITCH)
    await app.waitFor(
      `document.querySelector(${JSON.stringify(SWITCH)})?.getAttribute('aria-checked') === 'true'`,
      'the switch on',
    )
    // The icon is up: the ordinary description stays.
    await until(() => (host?.registrations() === 1 ? true : null), 10_000, 'the tray icon')
    expect(await description(app)).toBe(DESC)
    expect(stored()).toEqual({ enabled: true })
    await app.eval("window.hermes.send('window.control', { action: 'close' })")
    await app.waitFor('document.visibilityState === "hidden"', 'the window hidden')
    expect(app.process?.exitCode).toBeNull()
  })
}, 180_000)
