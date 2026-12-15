/**
 * A slash command that asks before it runs, in the real app against the real backend: `/undo`
 * answers with main's confirm (once, always, cancel); the window draws it as a card, a choice runs
 * the line again with the answer, and the taken-back prompt goes into the composer (main's desktop
 * prefill). Before, the window printed the question's words and nothing could answer it.
 */

import { afterEach, expect, test } from 'bun:test'
import { appendFileSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard, sendPrompt } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`
const CARD = '[data-slot=command-question]'
const BOX = '[data-composer-input]'
const buttons = `[...document.querySelectorAll('${CARD} button')]`

/** Type `/undo`, pick it from the list, run it. */
const undo = async (window: AppWindow): Promise<void> => {
  await window.eval(`document.querySelector('${BOX}').focus()`)
  await window.type('/undo')
  await window.waitFor(
    `[...document.querySelectorAll('[role="listbox"] button')].some(b => b.innerText.startsWith('/undo'))`,
    'the /undo row',
  )
  await window.press('Enter')
  await window.waitFor(`!document.querySelector('[role="listbox"]')`, 'the list to close on the pick')
  await window.press('Enter')
  await window.waitFor(`${buttons}.length === 3`, 'the confirm card with its three choices')
}

test('portal: /undo asks first; cancel keeps the turn, once takes it back into the composer', async () => {
  const w = await World.create([{ text: 'The first answer.' }])
  world = w
  const window = await w.launch()
  await guard(w, window, 'command-question', async () => {
    await sendPrompt(window, 'Keep this prompt')
    await window.waitFor(has('The first answer.'), 'the answer')
    await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')

    await undo(window)
    // The choices are main's, in its order; the last one cancels.
    await window.eval(`${buttons}.at(-1).click()`)
    await window.waitFor(`!document.querySelector('${CARD}')`, 'the card to leave on cancel')
    expect(await window.eval<boolean>(has('Keep this prompt'))).toBe(true)
    expect(await window.eval<boolean>(has('The first answer.'))).toBe(true)

    await undo(window)
    await window.eval(`${buttons}[0].click()`)
    await window.waitFor(`!document.querySelector('${CARD}')`, 'the card to leave on once')
    await window.waitFor(
      `document.querySelector('${BOX}').textContent === 'Keep this prompt'`,
      'the taken-back prompt in the composer',
    )
    await window.waitFor(`!${has('The first answer.')}`, 'the exchange to leave the thread')
  })
}, 120_000)

/** main's advanced-delegation, as tests/e2e/test_rpc_command_pick.py sets it up. */
const DELEGATION = `
plugins:
  enabled: [advanced-delegation]
delegation:
  model: helper-model
  backends:
    model_map:
      options:
        - {name: fast, description: Cheap and quick., provider: openrouter, model: google/gemini-3-flash-preview}
        - {name: deep, description: Slow and careful., provider: openrouter, model: anthropic/claude-opus-5}
      default: fast
`

test("portal: a plugin command's pickers are answered one at a time from the card", async () => {
  const w = await World.create([{ text: 'Unused.' }])
  world = w
  appendFileSync(join(w.home, 'config.yaml'), DELEGATION)
  mkdirSync(join(w.home, 'plugins', 'advanced-delegation'), { recursive: true })
  writeFileSync(
    join(w.home, 'plugins', 'advanced-delegation', 'plugin.yaml'),
    'name: advanced-delegation\nversion: 1.2.1\nkind: standalone\n',
  )
  const window = await w.launch()
  await guard(w, window, 'command-pick', async () => {
    await window.waitFor(`!!document.querySelector('${BOX}')`, 'the composer')
    await window.eval(`document.querySelector('${BOX}').focus()`)
    await window.type('/delegation')
    await window.waitFor(
      `[...document.querySelectorAll('[role="listbox"] button')].some(b => b.innerText.startsWith('/delegation'))`,
      'the /delegation row',
    )
    await window.press('Enter')
    await window.waitFor(`!document.querySelector('[role="listbox"]')`, 'the list to close on the pick')
    await window.press('Enter')
    const labels = `${buttons}.map(b => b.innerText.trim())`
    await window.waitFor(
      `${has('Delegation mode: Default. Switch to:')} && ${buttons}.length === 3`,
      'the mode picker',
    )
    expect(await window.eval<string[]>(labels)).toEqual(['Default (current)', 'Model routes', 'Cancel'])
    await window.eval(`${buttons}[1].click()`)
    await window.waitFor(has('Use Model routes from:'), 'the second question')
    await window.eval(`${buttons}[0].click()`)
    await window.waitFor(has('Delegation mode: Model routes, saved.'), 'the answer')
    expect(await window.eval<boolean>(`!document.querySelector('${CARD}')`)).toBe(true)
    expect(readFileSync(join(w.home, 'config.yaml'), 'utf8')).toContain('backend: model_map')
  })
}, 120_000)

// main's desktop draws /rollback itself from rollback.list / diff / restore (slash-desktop-commands.ts);
// commands.run has none for the desktop, so the window answered "not in this build".
test('portal: /rollback lists the chat checkpoints in main words, and says its usage', async () => {
  const w = await World.create([{ text: 'The first answer.' }])
  world = w
  appendFileSync(join(w.home, 'config.yaml'), '\ncheckpoints:\n  enabled: true\n')
  const window = await w.launch()
  await guard(w, window, 'rollback', async () => {
    await sendPrompt(window, 'Hello there')
    await window.waitFor(has('The first answer.'), 'the answer')
    const run = async (line: string): Promise<void> => {
      await window.eval(`document.querySelector('${BOX}').focus()`)
      await window.type(line)
      // Past the command's name the list of commands has closed: Enter runs the line.
      await window.waitFor(`!document.querySelector('[role="listbox"]')`, 'the command list closed')
      await window.press('Enter')
    }
    await run('/rollback list')
    await window.waitFor(has('No checkpoints yet for this working directory.'), 'the empty list')
    await run('/rollback diff')
    await window.waitFor(
      has('usage: /rollback [list] | diff <n|hash> | <n|hash> [file] [--all]'),
      'the usage',
    )
    expect(await window.eval<boolean>(has('not in this build'))).toBe(false)
  })
}, 120_000)
