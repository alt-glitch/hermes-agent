/**
 * A paste longer than 3,000 characters goes as a `.txt` file (main's large-paste.ts, 22e3888543):
 * the box keeps what the person types, the file's chip and the sent bubble read "Pasted content",
 * and the server holds the pasted words as the turn's file. A short paste stays in the box. The paste is the
 * editor's own: the system clipboard and Chromium's paste command, as Ctrl+V gives.
 */

import { expect, test } from 'bun:test'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

const TEXTBOX = '[data-composer-input]'
const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`

const paste = async (app: AppWindow, text: string): Promise<void> => {
  await app.eval(`navigator.clipboard.writeText(${JSON.stringify(text)}).then(() => true)`)
  await app.eval(`document.querySelector(${JSON.stringify(TEXTBOX)}).focus()`)
  const v = { key: 'v', code: 'KeyV', windowsVirtualKeyCode: 86, modifiers: 2 }
  await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...v, commands: ['paste'] })
  await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...v })
}

const boxText = `document.querySelector(${JSON.stringify(TEXTBOX)}).innerText.trim()`
const tiles = `[...document.querySelectorAll('.composer-attachment-label')].map(e => e.innerText)`

test('portal: a long paste goes as a Pasted content file; a short one stays in the box', async () => {
  const world = await World.create([{ text: 'Read the paste.' }])
  try {
    const app = await world.launch()
    await guard(world, app, 'large-paste', async () => {
      await app.waitFor(`!!document.querySelector(${JSON.stringify(TEXTBOX)})`, 'the composer')
      const long = 'Quarterly figures, line by line. '.repeat(100)
      await paste(app, long)
      await app.waitFor(`${tiles}.some(label => label === 'Pasted content (3.2 KB)')`, 'the pasted file chip')
      expect(await app.eval<string>(boxText)).toBe('')
      await app.type('Summarize the paste')
      await app.press('Enter')
      await app.waitFor(has('Read the paste.'), 'the reply')
      const sent = await app.eval<string[]>(
        `[...document.querySelectorAll('.prompt-attachment span')].map(e => e.innerText)`,
      )
      expect(sent).toEqual(['Pasted content'])
      // The server holds the paste, byte for byte, as the turn's attachment. (Whether the model reads an
      // attached text file is the server's: plans/core-v1.md "From desktop-v1", 2026-12-19.)
      const staged = readdirSync(join(world.home, 'attachments'), {
        recursive: true,
        encoding: 'utf8',
      }).filter(path => /pasted_content_[\w-]+\.txt$/.test(path))
      expect(staged).toHaveLength(1)
      expect(readFileSync(join(world.home, 'attachments', staged[0] ?? ''), 'utf8')).toBe(long)
      const request = world.requests().find(({ body }) => body['stream'] === true)
      expect(JSON.stringify(request?.body['messages']).includes('Summarize the paste')).toBe(true)

      // A paste of 3,000 characters or fewer is text in the box, as main keeps it.
      await paste(app, 'x'.repeat(3_000))
      await app.waitFor(`${boxText}.length === 3000`, 'the short paste in the box')
      expect(await app.eval<string[]>(tiles)).toEqual([])
    })
  } finally {
    world.close()
  }
}, 120_000)
