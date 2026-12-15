/**
 * F12 for keybindings, in the real app with real X key presses (main's 352b89d466): F12 toggles
 * DevTools and Chromium takes it before the page, so a binding on F12 works only because the window
 * claims the key and main forwards it. A binding on F12 runs from a real F12 (and DevTools stays
 * shut); recording a shortcut takes F12 as the key to bind.
 */

import { afterEach, expect, test } from 'bun:test'

import { pressKeys } from '../../../tests/e2e/harness'
import { guard } from './conversation.e2e.test'
import { AppWindow, World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const KEYBINDS = 'hermes.desktop.keybinds'
/** A call answered after the window's claim was sent: main has applied it (one window's IPC is in order). */
const BARRIER = "window.hermes.invoke('settings.get').then(() => true)"
const devtoolsOpen = async (window: AppWindow): Promise<boolean> =>
  (await AppWindow.targets(window.port)).some(target => target.url.startsWith('devtools://'))

test('portal: a shortcut bound to F12 runs from a real F12, which then leaves DevTools shut', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch({ prefs: { [KEYBINDS]: JSON.stringify({ 'keybinds.openPanel': [['F12']] }) } })
  await guard(w, app, 'f12-binding', async () => {
    await app.waitFor("!!document.querySelector('.portal-shell')", 'Portal ready', 60_000)
    await app.eval(BARRIER)
    pressKeys('F12')
    await app.waitFor("location.hash.includes('tab=keybinds')", 'the shortcuts page, from F12')
    expect(await devtoolsOpen(app)).toBe(false)
  })
}, 120_000)

test('portal: recording a shortcut takes F12 as the key to bind', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'f12-record', async () => {
    await app.waitFor("!!document.querySelector('.portal-shell')", 'Portal ready', 60_000)
    await app.eval('location.hash = "#/settings?tab=keybinds"')
    const button = `[...document.querySelectorAll('.s-bind-row')].find(row => row.querySelector('.s-bind-label')?.innerText === 'Open command palette')?.querySelector('button.s-bind-keys')`
    await app.waitFor(`!!(${button})`, 'the command palette row')
    await app.eval(`(${button}).focus(); (${button}).click()`)
    await app.waitFor(`(${button}).dataset.recording === 'true'`, 'recording')
    await app.eval(BARRIER)
    pressKeys('F12')
    await app.waitFor(
      `(${button}).dataset.recording === 'false' && (${button}).innerText.includes('F12')`,
      'F12 bound',
    )
    expect(await devtoolsOpen(app)).toBe(false)
    const saved = await app.eval<string>(
      `window.hermes.invoke('prefs.read').then(s => s.values[${JSON.stringify(KEYBINDS)}] ?? '')`,
    )
    expect(JSON.parse(saved)).toMatchObject({ 'nav.commandPalette': [['F12']] })
  })
}, 120_000)
