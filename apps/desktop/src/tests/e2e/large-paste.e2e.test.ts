/**
 * A paste longer than 3,000 characters goes as a `.txt` file (main's large-paste.ts, 22e3888543):
 * the box keeps what the person types, the file's chip and the sent bubble read "Pasted content",
 * and the model reads the pasted words. A short paste stays in the box. The paste is the
 * editor's own: the system clipboard and Chromium's paste command, as Ctrl+V gives.
 */

import { expect, test } from 'bun:test'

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
      const request = world.requests().find(({ body }) => body['stream'] === true)
      const messages = JSON.stringify(request?.body['messages'])
      expect(messages).toContain('Summarize the paste')
      expect(messages).toContain('Quarterly figures, line by line.')

      // A paste of 3,000 characters or fewer is text in the box, as main keeps it.
      await paste(app, 'x'.repeat(3_000))
      await app.waitFor(`${boxText}.length === 3000`, 'the short paste in the box')
      expect(await app.eval<string[]>(tiles)).toEqual([])
    })
  } finally {
    world.close()
  }
}, 120_000)
