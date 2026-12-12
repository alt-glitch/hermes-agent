/**
 * The command palette and the keyboard, in the real app against the real backend, in Portal:
 * Ctrl+K opens the palette, typing a chat's title and Enter opens that chat, a command row does
 * what it says (Keyboard shortcuts opens that settings page), and Ctrl+N from an open chat starts
 * an empty one with the keyboard in its composer. In the portal, "New chat in" starts the chat
 * with the agent picked.
 */

import { afterEach, test } from 'bun:test'
import { spawnSync } from 'node:child_process'

import { guard, sendPrompt } from './conversation.e2e.test'
import { HERMES, World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`
const PALETTE = `document.querySelector('[role="dialog"] [role="combobox"]')`

/** Ctrl plus a letter, as the keyboard sends it (DevTools modifier bit 2 is Ctrl). */
const chord = async (window: AppWindow, letter: string): Promise<void> => {
  const key = letter.toLowerCase()
  const base = {
    key,
    code: `Key${letter.toUpperCase()}`,
    windowsVirtualKeyCode: letter.toUpperCase().charCodeAt(0),
    modifiers: 2,
  }
  await window.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...base })
  await window.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...base })
}

const openPalette = async (window: AppWindow): Promise<void> => {
  await chord(window, 'K')
  await window.waitFor(`document.activeElement === ${PALETTE}`, 'the palette, its field focused')
}

/** The highlighted row's text. */
const highlighted = `document.querySelector('[role="option"][aria-selected="true"]')?.innerText ?? ''`

test(`portal: Ctrl+K finds a chat by its title and opens it`, async () => {
  const w = await World.create([{ text: 'The stored answer.' }])
  world = w
  w.seed('What was stored?')
  const window = await w.launch()
  await guard(w, window, `palette-chat-portal`, async () => {
    await window.waitFor(has('What was stored?'), 'the chat in the list')
    await openPalette(window)
    await window.type('what was stored')
    await window.waitFor(`(${highlighted}).includes('What was stored?')`, 'the chat as the best match')
    await window.press('Enter')
    await window.waitFor(`!${PALETTE}`, 'the palette to close')
    await window.waitFor(has('The stored answer.'), 'the chat open, its stored answer shown')
    await window.waitFor(`location.hash.length > 2`, 'the route naming the chat')
  })
}, 120_000)

test(`portal: a palette command does what it says`, async () => {
  const w = await World.create([{ text: 'unused' }])
  world = w
  const window = await w.launch()
  await guard(w, window, `palette-command-portal`, async () => {
    await window.waitFor(`!!document.querySelector('[data-composer-input]')`, 'the app, its composer drawn')
    await openPalette(window)
    await window.type('keyboard shortcuts')
    await window.waitFor(`(${highlighted}).startsWith('Keyboard shortcuts')`, 'the row as the best match')
    await window.press('Enter')
    await window.waitFor(`location.hash.includes('tab=keybinds')`, 'the shortcuts settings page')
    // Escape closes the palette without running anything.
    await openPalette(window)
    await window.press('Escape')
    await window.waitFor(`!${PALETTE}`, 'the palette to close on Escape')
    await window.waitFor(`location.hash.includes('tab=keybinds')`, 'still on the shortcuts page')
  })
}, 120_000)

test(`portal: Ctrl+N from an open chat starts an empty one`, async () => {
  const w = await World.create([{ text: 'The stored answer.' }])
  world = w
  w.seed('What was stored?')
  const window = await w.launch()
  await guard(w, window, `new-chat-portal`, async () => {
    const row = `[...document.querySelectorAll('button')].find(b => b.innerText.trim() === 'What was stored?')`
    await window.waitFor(`!!(${row})`, 'the chat row')
    await window.eval(`(${row}).click()`)
    await window.waitFor(has('The stored answer.'), 'the chat open')
    await chord(window, 'N')
    await window.waitFor(`location.hash === '#/' || location.hash === ''`, 'the new-chat route')
    await window.waitFor(`!document.body.innerText.includes('The stored answer.')`, 'the old chat gone')
    await window.waitFor(
      `document.activeElement?.hasAttribute('data-composer-input') && (document.activeElement.value ?? document.activeElement.textContent) === ''`,
      'an empty composer with the keyboard',
    )
  })
}, 120_000)

test('portal: New chat in another agent starts the chat with that agent', async () => {
  const w = await World.create([{ text: 'Research answers.' }])
  world = w
  const made = spawnSync(HERMES, ['profile', 'create', 'research', '--clone'], {
    env: { ...process.env, HERMES_HOME: w.home },
    cwd: w.home,
    encoding: 'utf8',
    timeout: 60_000,
  })
  if (made.status !== 0) throw new Error(`profile create failed: ${made.stderr}`)
  const window = await w.launch()
  await guard(w, window, 'new-chat-in', async () => {
    const trigger = `document.querySelector('[role="combobox"][aria-label^="New chat in"]')`
    await window.waitFor(
      `!!document.querySelector('[role="group"][aria-label^="Research"]')`,
      'the Research agent',
    )
    await window.eval(`(${trigger}).focus()`)
    await window.press('Enter')
    const option = `[...document.querySelectorAll('[role="option"]')].find(o => o.getAttribute('aria-label')?.startsWith('Research'))`
    await window.waitFor(`!!(${option})`, 'the Research option')
    await window.eval(`(${option}).focus()`)
    await window.press('Enter')
    await window.waitFor(`!document.querySelector('[role="listbox"]')`, 'the picker to close')
    await window.waitFor(
      `(${trigger})?.getAttribute('aria-label').includes('Research')`,
      'the picker naming Research',
    )
    await sendPrompt(window, 'Ask the research agent')
    await window.waitFor(`location.hash.includes('profile=research')`, 'the chat owned by Research')
    await window.waitFor(
      `document.querySelector('[role="group"][aria-label^="Research"]')?.innerText.includes('Ask the research agent')`,
      'the chat listed under Research',
    )
  })
}, 120_000)

test('portal: the palette takes familiar names to their new destinations', async () => {
  const w = await World.create([])
  world = w
  const window = await w.launch()
  await guard(w, window, 'palette-renames', async () => {
    await window.waitFor("!!document.querySelector('[data-composer-input]')", 'the composer')
    await openPalette(window)
    await window.type('scheduled jobs')
    await window.waitFor(
      `(${highlighted}).startsWith('Routines') && (${highlighted}).includes('Formerly Cron jobs')`,
      'Routines offered first',
    )
    await window.press('Enter')
    await window.waitFor("!!document.querySelector('.routines-new')", 'the Routines page')
    await openPalette(window)
    await window.type('sessions')
    await window.waitFor(
      `(${highlighted}).startsWith('Chats') && (${highlighted}).includes('Formerly Sessions')`,
      'Chats offered first',
    )
    await window.press('Enter')
    await window.waitFor(
      "!!document.querySelector('[data-composer-input]') && !!document.querySelector('.portal-chat-search, [data-open-chat-search]')",
      'back to Chats',
    )
  })
})
