/**
 * The menus a user reaches from the chat screen, in the real app against the real backend, in both
 * shells: rename a chat from its row's menu (the list shows the name the server stored), and pick
 * a reasoning effort from the composer's pill (saved to the agent's config.yaml, shown on the pill).
 */

import { afterEach, test } from 'bun:test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { until, World, type AppWindow } from './world'

const SHELL_KEY = 'hermes.desktop.agentShell.v1'
const SHELLS = ['portal', 'classic'] as const

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const prefs = (shell: string) => (shell === 'classic' ? { [SHELL_KEY]: 'false' } : {})
const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`

/** Radix opens a menu from the keyboard (or a pointer press), not from a synthetic click. */
const openMenu = async (window: AppWindow, trigger: string, what: string): Promise<void> => {
  await window.waitFor(`!!(${trigger})`, what)
  await window.eval(`(${trigger}).focus()`)
  await window.press('Enter')
  await window.waitFor(`!!document.querySelector('[role="menu"]')`, `the menu of ${what}`)
}

const pick = async (window: AppWindow, role: string, text: string): Promise<void> => {
  const item = `[...document.querySelectorAll('[role="${role}"]')].find(e => e.innerText.trim() === ${JSON.stringify(text)})`
  await window.waitFor(`!!(${item})`, `the item ${text}`)
  await window.eval(`(${item}).click()`)
}

for (const shell of SHELLS) {
  test(`${shell}: rename a chat from its row menu`, async () => {
    const w = await World.create([{ text: 'The stored answer.' }])
    world = w
    w.seed('What was stored?')
    const window = await w.launch({ prefs: prefs(shell) })
    await guard(w, window, `rename-${shell}`, async () => {
      const trigger = `[...document.querySelectorAll('.portal-chat-row-actions, .classic-session-actions')].find(b => b.parentElement.innerText.includes('What was stored?'))`
      await openMenu(window, trigger, 'the row')
      await pick(window, 'menuitem', 'Rename…')
      await window.waitFor(
        `document.activeElement?.classList.contains('app-dialog-input') && document.activeElement.selectionEnd > 0`,
        'the name field, selected',
      )
      await window.type('Renamed from the menu')
      await window.press('Enter')
      await window.waitFor(`!document.querySelector('.app-dialog-input')`, 'the dialog to close')
      await window.waitFor(has('Renamed from the menu'), 'the new name in the list')
    })
  }, 120_000)

  test(`${shell}: pick a reasoning effort from the composer`, async () => {
    const w = await World.create([{ text: 'unused' }])
    world = w
    const window = await w.launch({ prefs: prefs(shell) })
    await guard(w, window, `effort-${shell}`, async () => {
      await openMenu(window, `document.querySelector('[aria-label^="Effort: "]')`, 'the effort pill')
      await pick(window, 'menuitemradio', 'High')
      await until(
        async () =>
          /reasoning_effort:\s*high/.test(readFileSync(join(w.home, 'config.yaml'), 'utf8')) || null,
        15_000,
        'agent.reasoning_effort: high in config.yaml',
      )
      await window.waitFor(`!!document.querySelector('[aria-label="Effort: High"]')`, 'the pill showing High')
    })
  }, 120_000)
}
