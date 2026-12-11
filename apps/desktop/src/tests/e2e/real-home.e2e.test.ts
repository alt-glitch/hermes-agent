/**
 * The operator's bar, end to end in the real app on a copy of a real home (`_refs/hermes-homes/zephyr`:
 * the operator's workstation home, redacted, with its 80 most recent sessions): open the app, pick up
 * an existing conversation and read its history, send a message, see the tool run after approving
 * its command, attach an image and send it, switch to another existing conversation and back. Only
 * the model is a stand-in (the fake provider, set through `hermes config set` as a person would).
 */

import { afterEach, expect, test } from 'bun:test'
import { writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard, sendPrompt } from './conversation.e2e.test'
import { World, type AppWindow, type Step } from './world'

const SHELL_KEY = 'hermes.desktop.agentShell.v1'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

/** Two of zephyr's stored conversations (titles from its `state.db`) and words from their history. */
const DEBUG = { title: 'Debug failing Customer IO syncs', said: 'the live test run completed cleanly' }
const BOOKING = { title: 'Book Comal on MG Road for 3' }

/** A 2x2 red PNG. */
const PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFklEQVR4nGP4z8DAwMDAxMDAwMDAAAANHQEDasKb6QAAAABJRU5ErkJggg==',
  'base64',
)

const STEPS: readonly Step[] = [
  // Not one the home already allows (its `command_allowlist` holds recursive delete): this one asks.
  { tool_calls: [{ name: 'terminal', arguments: { command: "find build-output -name '*.tmp' -delete" } }] },
  { text: 'The temporary files are gone.' },
  { text: 'A tiny red square.' },
]

const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`

const openRow = async (window: AppWindow, title: string): Promise<void> => {
  const rows = `[...document.querySelectorAll('.portal-chat-row-main, .classic-session-title')]`
  await window.waitFor(
    `${rows}.some(b => b.innerText.trim() === ${JSON.stringify(title)})`,
    `the row ${title}`,
  )
  await window.eval(`${rows}.find(b => b.innerText.trim() === ${JSON.stringify(title)}).click()`)
}

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: on a copy of a real home: pick up a chat, send, approve a command, attach an image, switch`, async () => {
    const w = await World.create(STEPS, { home: 'zephyr', aux: 'A titled chat' })
    world = w
    const window = await w.launch({ prefs: shell === 'classic' ? { [SHELL_KEY]: 'false' } : {} })
    await guard(w, window, `real-home-${shell}`, async () => {
      // The home's own conversations are listed; one opens with its history.
      await openRow(window, DEBUG.title)
      await window.waitFor(has(DEBUG.said), 'the stored history', 60_000)
      const route = await window.eval<string>('location.hash')

      // A message into it runs a command that needs approval; approved, the tool runs and the reply lands.
      await sendPrompt(window, shell, 'Delete the temporary build files.')
      await window.waitFor(`!!document.querySelector('.approval-card')`, 'the approval card', 90_000)
      expect(await window.eval<string>(`document.querySelector('.approval-detail').innerText`)).toContain(
        "find build-output -name '*.tmp' -delete",
      )
      await window.click('.approval-run')
      await window.waitFor(has('The temporary files are gone.'), 'the reply after approving', 90_000)
      await window.waitFor(
        `[...document.querySelectorAll('button')].some(b => /find build-output/.test(b.innerText))`,
        'the tool row',
      )
      expect(await window.eval<string>('location.hash')).toBe(route)

      // An image dropped on the composer is attached and sent with the prompt.
      const image = join(w.dir, 'square.png')
      writeFileSync(image, PNG)
      const box = await window.eval<{ x: number; y: number }>(
        `(() => { const r = document.querySelector('[data-composer-input]').getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 } })()`,
      )
      const data = { items: [], files: [image], dragOperationsMask: 1 }
      for (const type of ['dragEnter', 'dragOver', 'drop'] as const)
        await window.page.call('Input.dispatchDragEvent', { type, x: box.x, y: box.y, data })
      await window.waitFor(`!!document.querySelector('.composer-attachment')`, 'the attachment chip')
      await sendPrompt(window, shell, 'What is in this picture?')
      await window.waitFor(has('A tiny red square.'), 'the reply about the image', 90_000)
      const sent = w.requests().at(-1)?.body
      expect(JSON.stringify(sent)).toMatch(/image_url|square\.png|@image:/)

      // Another stored conversation, then back: each shows its own messages.
      await openRow(window, BOOKING.title)
      await window.waitFor(`location.hash !== ${JSON.stringify(route)}`, 'the other chat')
      await window.waitFor(`!${has('The temporary files are gone.')}`, 'the first chat gone from view')
      await openRow(window, DEBUG.title)
      await window.waitFor(has('A tiny red square.'), 'the first chat again with what was sent')
    })
  }, 300_000)
}
