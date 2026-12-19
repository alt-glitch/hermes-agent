/**
 * Slash commands the window finishes itself, in the real app against the real backend. `/undo`
 * takes the last exchange back and hands its prompt to the composer for editing (main's desktop
 * prefill, `dispatch.type === 'prefill'`; the reply's `draft` effect here): before, the window
 * dropped the effect and the prompt was gone. The desktop is not asked to confirm (main's desktop
 * never was; the server skips the gate for it).
 */

import { afterEach, expect, test } from 'bun:test'
import { appendFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard, sendPrompt } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`
const BOX = '[data-composer-input]'

/** Type `line` (a command and its words) and run it: past the name the command list has closed. */
const run = async (window: AppWindow, line: string): Promise<void> => {
  await window.eval(`document.querySelector('${BOX}').focus()`)
  await window.type(line)
  await window.waitFor(`!document.querySelector('[role="listbox"]')`, 'the command list closed')
  await window.press('Enter')
}

/** Type `line` and press Enter whatever the list shows. */
const enter = async (window: AppWindow, line: string): Promise<void> => {
  await window.eval(`document.querySelector('${BOX}').focus()`)
  await window.type(line)
  await window.press('Enter')
}

test('portal: /undo takes the last exchange back and puts its prompt in the composer', async () => {
  const w = await World.create([{ text: 'The first answer.' }])
  world = w
  const window = await w.launch()
  await guard(w, window, 'command-undo', async () => {
    await sendPrompt(window, 'Keep this prompt')
    await window.waitFor(has('The first answer.'), 'the answer')
    await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')
    await run(window, '/undo 1')
    await window.waitFor(
      `document.querySelector('${BOX}').textContent === 'Keep this prompt'`,
      'the taken-back prompt in the composer',
    )
    await window.waitFor(`!${has('The first answer.')}`, 'the exchange to leave the thread')
    expect(await window.eval<boolean>(`!!document.querySelector('.thread-command')`)).toBe(true)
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
    await run(window, '/rollback list')
    await window.waitFor(has('No checkpoints yet for this working directory.'), 'the empty list')
    await run(window, '/rollback diff')
    await window.waitFor(
      has('usage: /rollback [list] | diff <n|hash> | <n|hash> [file] [--all]'),
      'the usage',
    )
    expect(await window.eval<boolean>(has('not in this build'))).toBe(false)
  })
}, 120_000)

// main's desktop answers a typed command it has no surface for itself (desktopSlashUnavailableMessage,
// desktopSubcommandUnavailableMessage) and opens the model picker for /model. Before, each of these lines
// went to the model as a prompt (a turn, tokens spent, an answer about nothing).
test('portal: a command with no desktop surface answers in main words and nothing goes to the model', async () => {
  const w = await World.create([{ text: 'The first answer.' }])
  world = w
  const window = await w.launch()
  await guard(w, window, 'no-surface', async () => {
    await sendPrompt(window, 'Hello there')
    await window.waitFor(has('The first answer.'), 'the answer')
    await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')
    await run(window, '/reload skills')
    await window.waitFor(
      has(
        '/reload is not shown in the desktop slash palette. Use the relevant desktop control or terminal interface instead.',
      ),
      'the advanced notice',
    )
    // Not offered, so the list says "No matches." while it is typed; Enter still answers it.
    await enter(window, '/quit')
    await window.waitFor(has('/quit is only available in the terminal interface.'), 'the terminal notice')
    await run(window, '/skills install foo')
    await window.waitFor(
      has(
        '/skills install is not available in the desktop app — use the terminal for it. Available here: pending, approve, reject, diff, approval.',
      ),
      'the subcommand notice',
    )
    await enter(window, '/model')
    await window.waitFor(
      `!!document.querySelector('[data-slot=model-picker-filter-bar]')`,
      'the model picker',
    )
    const sent = JSON.stringify(w.requests().map(r => r.body))
    for (const line of ['/reload skills', '/quit', '/skills install foo', '/model'])
      expect(sent).not.toContain(line)
    expect(
      await window.eval<number>(`document.querySelectorAll('[data-composer-input]')[0].textContent.length`),
    ).toBe(0)
  })
}, 120_000)
