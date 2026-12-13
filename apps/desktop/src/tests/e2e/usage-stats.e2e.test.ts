/**
 * The usage-stats question in the real app against a real backend: the notifications tray's offer
 * opens "Help improve Hermes" and an answer lands in config.yaml exactly as `hermes setup` writes
 * it (both opt-ins and the offer version), and Settings' one switch turns both on and both off.
 */
import { expect, test } from 'bun:test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { until, World } from './world'

const card = (name: string) =>
  `[...document.querySelectorAll('.tray-card')].find(e => e.innerText.includes(${JSON.stringify(name)}))`
const SWITCH = '[role="switch"][aria-label="Share usage stats with Nous"]'
const BELL = '.portal-nav-row[aria-label="Notifications"]'
const READY = `!!document.querySelector(${JSON.stringify(`${SWITCH}:not([disabled])`)})`

const consent = (world: World): string => {
  const text = readFileSync(join(world.home, 'config.yaml'), 'utf8')
  const enabled = /enabled:\s*(true|false)/.exec(text)?.[1] ?? '-'
  const send = /send:\s*(true|false)/.exec(text)?.[1] ?? '-'
  const version = /offer_version:\s*(\d+)/.exec(text)?.[1] ?? '-'
  return `${enabled}/${send}/${version}`
}

test('usage stats: the tray offer answers once and the answer is the terminal’s answer', async () => {
  const world = await World.create([])
  try {
    const app = await world.launch({
      prefs: { 'hermes.desktop.guidance.v1': '{"usageStatsOffer":"deferred"}' },
    })
    await guard(world, app, 'usage-stats-tray', async () => {
      await app.waitFor(`!!document.querySelector(${JSON.stringify(BELL)})`, 'the Notifications row')
      await app.click(BELL)
      await app.waitFor(`!!${card('Share usage stats?')}`, 'the usage-stats notice in the tray')
      await app.eval(`${card('Share usage stats?')}.querySelector('.tray-card-action').click()`)
      await app.waitFor(
        "[...document.querySelectorAll('[role=dialog]')].some(d => d.innerText.includes('Help improve Hermes'))",
        'the explainer',
      )
      // Neither answer has focus; Not now decides nothing.
      expect(await app.eval<string>('document.activeElement?.getAttribute("role") ?? ""')).toBe('dialog')
      await app.eval(
        "[...document.querySelectorAll('[role=dialog] button')].find(b => b.innerText === 'Share stats').click()",
      )
      await until(
        async () => consent(world) === 'true/true/2' || null,
        15_000,
        'consent written to config.yaml',
      )
      await app.waitFor("!document.querySelector('[role=dialog]')", 'the explainer closed')
      await app.click(BELL)
      await app.waitFor("!!document.querySelector('.tray')", 'the tray again')
      expect(await app.eval<boolean>(`!${card('Share usage stats?')}`)).toBe(true)
    })
  } finally {
    world.close()
  }
}, 180_000)

test('usage stats: the Settings switch sets both opt-ins and clears both', async () => {
  const world = await World.create([])
  try {
    const app = await world.launch()
    await guard(world, app, 'usage-stats-settings', async () => {
      await app.eval('location.hash = "#/settings?tab=config:safety"')
      await app.waitFor(READY, 'the usage-stats switch')
      expect(
        await app.eval<string>(
          `document.querySelector(${JSON.stringify(SWITCH)}).getAttribute('aria-checked')`,
        ),
      ).toBe('false')
      await app.click(SWITCH)
      await until(async () => consent(world) === 'true/true/2' || null, 15_000, 'both opt-ins on')
      await app.waitFor(
        `document.querySelector(${JSON.stringify(SWITCH)})?.getAttribute('aria-checked') === 'true'`,
        'the switch on',
      )
      await app.waitFor(READY, 'the switch settled')
      await app.click(SWITCH)
      await until(async () => consent(world) === 'false/false/2' || null, 15_000, 'both opt-ins off')
    })
  } finally {
    world.close()
  }
}, 180_000)
