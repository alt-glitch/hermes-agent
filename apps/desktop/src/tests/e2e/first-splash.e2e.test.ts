/** The first launch greets a new install with "Welcome to Hermes" and someone who used Hermes before with
 *  "Hermes got a new look" (main's first-time and rename splashes), once per machine. */
import { afterEach, expect, test } from 'bun:test'
import { once } from 'node:events'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

/** An empty guidance ledger: nothing decided yet, as on a machine that never ran the Desktop. */
const FIRST_LAUNCH = { 'hermes.desktop.guidance.v1': '{}' }
const ledger = (w: World): Record<string, unknown> => {
  const doc = JSON.parse(readFileSync(join(w.home, 'ui-preferences.json'), 'utf8')) as {
    values: Record<string, string>
  }
  return JSON.parse(doc.values['hermes.desktop.guidance.v1'] ?? '{}') as Record<string, unknown>
}

test('portal: a new install meets Welcome to Hermes over the chat area; a nav click closes it for good', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch({ prefs: FIRST_LAUNCH })
  await guard(w, app, 'first-splash-fresh', async () => {
    await app.waitFor("!!document.querySelector('[data-splash=first-time]')", 'the welcome guide')
    expect(await app.eval("!!document.querySelector('[data-splash=rename]')")).toBe(false)
    // It covers the chat area only: the chat under it is inert, the rail and the tab strip stay live.
    expect(await app.eval("document.querySelector('.portal-stage-body').inert")).toBe(true)
    expect(await app.eval("!!document.querySelector('.portal-stage-bar [role=tablist]')")).toBe(true)
    // A click in the nav closes it and still goes where it was going (main splash-layer.tsx).
    await app.click('[data-nav-spot="profiles"]')
    await app.waitFor(
      "!document.querySelector('[data-splash]') && location.hash.startsWith('#/profiles')",
      'the splash closed by the nav, on Agents',
    )
    // Seen (the tray lists it only once the stored ledger says so), and never the rename splash.
    await app.click('.portal-nav-row[aria-label="Notifications"]')
    await app.waitFor(
      "[...document.querySelectorAll('.tray-card')].some(e => e.innerText.includes('Meet Hermes'))",
      'the reopenable welcome in the tray',
    )
    expect(
      await app.eval(
        "[...document.querySelectorAll('.tray-card')].some(e => e.innerText.includes('Hermes got a new look'))",
      ),
    ).toBe(false)
  })
  // Decided for good: the ledger is what keeps the next launch from opening it again (first-splash.prop).
  expect(ledger(w)).toEqual({ firstTimeSplash: 'seen', renameSplash: 'not_applicable' })
}, 120_000)

test('portal: someone who used Hermes before meets Hermes got a new look until they close it', async () => {
  const w = await World.create([{ text: 'Seeded.' }])
  world = w
  w.seed('An earlier chat')
  const first = await w.launch({ prefs: FIRST_LAUNCH })
  await guard(w, first, 'first-splash-existing', async () => {
    await first.waitFor("!!document.querySelector('[data-splash=rename]')", 'what moved')
    expect(await first.eval("!!document.querySelector('[data-splash=first-time]')")).toBe(false)
    // Quitting while it is up is not a close (main rename-splash.ts): nothing is marked seen.
    if (!first.process) throw new Error('Missing Electron process')
    const exited = once(first.process, 'exit')
    first.requestQuit()
    expect((await exited)[0]).toBe(0)
  })
  expect(ledger(w)).toEqual({ firstTimeSplash: 'not_applicable' })
  const next = await w.launch()
  await guard(w, next, 'first-splash-existing-again', async () => {
    await next.waitFor("!!document.querySelector('[data-splash=rename]')", 'what moved, again')
    // A row lights its place in the rail (Settings holds Machines); it does not navigate.
    const machines = `[...document.querySelectorAll('.discovery-welcome-place')].find(e => e.getAttribute('aria-label').includes('Machines'))`
    // A hovered row outranks a tapped one (main splash-surface.tsx): park the pointer off the card first,
    // or wherever the display left it decides which row is lit.
    await next.page.call('Input.dispatchMouseEvent', { type: 'mouseMoved', x: 1, y: 1 })
    await next.eval(`${machines}.click()`)
    await next.waitFor(
      `document.querySelector('[data-nav-spot="settings"]').dataset.splashHighlight === 'true'`,
      'Settings lit for Machines',
    )
    expect(await next.eval('location.hash')).not.toContain('settings')
    await next.press('Escape')
    await next.waitFor("!document.querySelector('[data-splash]')", 'the guide closed')
    // The close hands focus to the composer a frame later; a bell click inside that frame lost the tray.
    await settled(next)
    // Seen: the tray offers it again from now on.
    await next.click('.portal-nav-row[aria-label="Notifications"]')
    await next.waitFor(
      "[...document.querySelectorAll('.tray-card')].some(e => e.innerText.includes('Hermes got a new look'))",
      'the reopenable splash in the tray',
    )
  })
  expect(ledger(w)).toEqual({ renameSplash: 'seen', firstTimeSplash: 'not_applicable' })
}, 180_000)

/** Let a key's dispatch, and the splash's after-dispatch Escape check, finish. */
const settled = (app: { eval: (code: string) => Promise<unknown> }) =>
  app.eval('new Promise(done => setTimeout(() => requestAnimationFrame(() => done(true))))')

test('portal: the welcome under the first-run setup card is not closed by an Escape nobody aimed at it', async () => {
  const w = await World.create([], { configured: false })
  world = w
  const app = await w.launch({ prefs: FIRST_LAUNCH })
  await guard(w, app, 'first-splash-under-setup', async () => {
    // Main draws the splash under the setup card (golden no-provider-portal/chat).
    await app.waitFor(
      "!!document.querySelector('.setup-card') && !!document.querySelector('[data-splash=first-time]')",
      'the setup card over the welcome',
    )
    await app.press('Escape')
    await settled(app)
    expect(await app.eval("!!document.querySelector('[data-splash=first-time]')")).toBe(true)
    expect(ledger(w)['firstTimeSplash']).toBeUndefined()
    // Once the card is gone the splash is in front, and Escape closes it.
    await app.eval(
      `[...document.querySelectorAll('.setup-card button')].find(e => e.innerText.includes('choose a provider later')).click()`,
    )
    await app.waitFor("!document.querySelector('.setup-card')", 'the card set aside')
    await app.press('Escape')
    await app.waitFor("!document.querySelector('[data-splash]')", 'the welcome closed')
  })
}, 120_000)

test('portal: a splash waiting off the chat is not closed by a rail click, and shows on the chat again', async () => {
  const w = await World.create([{ text: 'Seeded.' }])
  world = w
  w.seed('An earlier chat')
  const app = await w.launch({ prefs: FIRST_LAUNCH })
  await guard(w, app, 'first-splash-off-chat', async () => {
    await app.waitFor("!!document.querySelector('[data-splash=rename]')", 'what moved')
    // Leave the chat without the nav (a deep link): Settings covers the workspace, no splash is painted.
    await app.eval('location.hash = "#/settings"')
    await app.waitFor("!document.querySelector('[data-splash]')", 'no splash over Settings')
    await app.click('[data-nav-spot="profiles"]')
    await app.waitFor("location.hash.startsWith('#/profiles')", 'Agents')
    await settled(app)
    expect(ledger(w)['renameSplash']).toBeUndefined()
    await app.click('[data-nav-spot="chat"]')
    await app.waitFor("!!document.querySelector('[data-splash=rename]')", 'the splash back over the chat')
  })
}, 120_000)
