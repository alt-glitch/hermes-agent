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

test('portal: a new install meets Welcome to Hermes, and the ledger settles both splashes', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch({ prefs: FIRST_LAUNCH })
  await guard(w, app, 'first-splash-fresh', async () => {
    await app.waitFor("!!document.querySelector('.introduction[data-guide=first-time]')", 'the welcome guide')
    expect(await app.eval("!!document.querySelector('.introduction[data-guide=rename]')")).toBe(false)
    await app.press('Escape')
    await app.waitFor("!document.querySelector('.introduction')", 'the guide closed')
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
    await first.waitFor("!!document.querySelector('.introduction[data-guide=rename]')", 'what moved')
    expect(await first.eval("!!document.querySelector('.introduction[data-guide=first-time]')")).toBe(false)
    // Quitting while it is up is not a close (main rename-splash.ts): nothing is marked seen.
    if (!first.process) throw new Error('Missing Electron process')
    const exited = once(first.process, 'exit')
    first.requestQuit()
    expect((await exited)[0]).toBe(0)
  })
  expect(ledger(w)).toEqual({ firstTimeSplash: 'not_applicable' })
  const next = await w.launch()
  await guard(w, next, 'first-splash-existing-again', async () => {
    await next.waitFor("!!document.querySelector('.introduction[data-guide=rename]')", 'what moved, again')
    await next.press('Escape')
    await next.waitFor("!document.querySelector('.introduction')", 'the guide closed')
    // Seen: the tray offers it again from now on.
    await next.click('.portal-nav-row[aria-label="Notifications"]')
    await next.waitFor(
      "[...document.querySelectorAll('.tray-card')].some(e => e.innerText.includes('Hermes got a new look'))",
      'the reopenable splash in the tray',
    )
  })
  expect(ledger(w)).toEqual({ renameSplash: 'seen', firstTimeSplash: 'not_applicable' })
}, 180_000)
