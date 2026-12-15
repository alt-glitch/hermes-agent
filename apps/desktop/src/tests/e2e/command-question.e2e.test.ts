/**
 * A slash command that asks before it runs, in the real app against the real backend: `/undo`
 * answers with main's confirm (once, always, cancel); the window draws it as a card, a choice runs
 * the line again with the answer, and the taken-back prompt goes into the composer (main's desktop
 * prefill). Before, the window printed the question's words and nothing could answer it.
 */

import { afterEach, expect, test } from 'bun:test'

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
