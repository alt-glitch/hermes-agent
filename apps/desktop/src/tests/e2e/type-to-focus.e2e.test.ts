/**
 * Type-to-focus (main lib/keybinds/composer-focus-keys.ts, app/hooks/use-keybinds.ts): a printable key no
 * command takes, pressed on the chat's chrome, focuses the composer and is its first character; `/` (the
 * soft composer.focus) types itself. A control keeps the Space it activates with, and an open menu keeps
 * its keys. The words reach the server: the draft took them, not only the box. A paste on the chrome is the
 * composer's paste (main paste-to-focus.ts).
 */

import { expect, test } from 'bun:test'

import { guard } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

const TEXTBOX = '[data-composer-input]'
const boxText = `document.querySelector(${JSON.stringify(TEXTBOX)}).innerText.trim()`
const inBox = `document.activeElement === document.querySelector(${JSON.stringify(TEXTBOX)})`
const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`

/** One key as the keyboard sends it: keydown with its character, then keyup. */
const key = async (app: AppWindow, char: string): Promise<void> => {
  const upper = char.toUpperCase()
  const code = char === ' ' ? 'Space' : char === '/' ? 'Slash' : `Key${upper}`
  const vk = char === ' ' ? 32 : char === '/' ? 191 : upper.charCodeAt(0)
  const base = { key: char, code, windowsVirtualKeyCode: vk }
  await app.page.call('Input.dispatchKeyEvent', { type: 'keyDown', ...base, text: char })
  await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...base })
}

const typeKeys = async (app: AppWindow, text: string): Promise<void> => {
  for (const char of text) await key(app, char) // oxlint-disable-line no-await-in-loop -- one key at a time
}

test('portal: typing on the chat chrome writes into the composer; controls and menus keep their keys', async () => {
  const world = await World.create([{ text: 'Noted.' }])
  try {
    const app = await world.launch()
    await guard(world, app, 'type-to-focus', async () => {
      await app.waitFor(`!!document.querySelector(${JSON.stringify(TEXTBOX)})`, 'the composer')
      // Nothing focused: the letters go to the composer, which keeps the keyboard.
      await app.eval('(document.activeElement?.blur(), true)')
      await typeKeys(app, 'hello there')
      await app.waitFor(`${inBox} && ${boxText} === 'hello there'`, 'the words in the composer')
      await app.press('Enter')
      await app.waitFor(has('Noted.'), 'the reply')
      const request = world.requests().find(({ body }) => body['stream'] === true)
      expect(JSON.stringify(request?.body['messages']).includes('hello there')).toBe(true)

      // From a focused chat row (a button): a letter still goes to the composer, Space stays the row's.
      const row = "document.querySelector('.portal-session-item[data-selected=true] .portal-session-open')"
      await app.waitFor(`!!${row}`, 'the chat row')
      await app.eval(`${row}.focus()`)
      await key(app, ' ')
      expect(await app.eval<boolean>(`document.activeElement === ${row}`)).toBe(true)
      expect(await app.eval<string>(boxText)).toBe('')
      await key(app, 'q')
      await app.waitFor(`${inBox} && ${boxText} === 'q'`, 'a letter from the row')

      // The soft `/` types itself (main composerFocusSoftTypeChar): the slash menu opens on it.
      await app.eval(`(document.querySelector(${JSON.stringify(TEXTBOX)}).blur(), true)`)
      await key(app, '/')
      await app.waitFor(`${inBox} && ${boxText} === 'q/'`, 'the slash in the composer')

      // An open menu keeps its keys (main OVERLAY_SURFACE): the letter is the menu's, not the composer's.
      await app.eval(`(document.querySelector(${JSON.stringify(TEXTBOX)}).blur(), true)`)
      // Radix opens a menu from the keyboard (or a pointer press), not from a synthetic click.
      await app.eval(
        "document.querySelector('.portal-session-item[data-selected=true] .portal-row-action').focus()",
      )
      await app.press('Enter')
      await app.waitFor("!!document.querySelector('[role=menu]')", 'the chat menu')
      await key(app, 'x')
      expect(await app.eval<string>(boxText)).toBe('q/')
    })
  } finally {
    world.close()
  }
}, 120_000)

/** Ctrl+V as the keyboard gives it: the system clipboard and Chromium's paste command, wherever the focus is. */
const paste = async (app: AppWindow, text: string): Promise<void> => {
  await app.eval(`navigator.clipboard.writeText(${JSON.stringify(text)}).then(() => true)`)
  const v = { key: 'v', code: 'KeyV', windowsVirtualKeyCode: 86, modifiers: 2 }
  await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...v, commands: ['paste'] })
  await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...v })
}

// main paste-to-focus.ts (34e4ca14e8): a paste on the chrome is the composer's paste, by its own rules.
test('portal: a paste with nothing focused lands in the composer: text, a long one as its file, an image', async () => {
  const world = await World.create([{ text: 'Read it.' }])
  try {
    const app = await world.launch()
    await guard(world, app, 'paste-to-focus', async () => {
      await app.waitFor(`!!document.querySelector(${JSON.stringify(TEXTBOX)})`, 'the composer')
      await app.eval('(document.activeElement?.blur(), true)')
      await paste(app, 'Shipping notes for Friday')
      await app.waitFor(`${inBox} && ${boxText} === 'Shipping notes for Friday'`, 'the paste in the composer')
      await app.eval(`(document.querySelector(${JSON.stringify(TEXTBOX)}).blur(), true)`)
      await paste(app, 'Quarterly figures, line by line. '.repeat(100))
      await app.waitFor(
        `[...document.querySelectorAll('.composer-attachment-label')].some(e => e.innerText === 'Pasted content (3.2 KB)')`,
        'the long paste as a file',
      )
      expect(await app.eval<string>(boxText)).toBe('Shipping notes for Friday')
      // An image on the clipboard attaches, as a paste in the box does.
      await app.eval(`(document.querySelector(${JSON.stringify(TEXTBOX)}).blur(), true)`)
      await app.eval(`(async () => {
        const canvas = document.createElement('canvas')
        canvas.width = 4
        canvas.height = 4
        canvas.getContext('2d').fillRect(0, 0, 4, 4)
        const png = await new Promise(done => canvas.toBlob(done, 'image/png'))
        await navigator.clipboard.write([new ClipboardItem({ 'image/png': png })])
        return true
      })()`)
      const v = { key: 'v', code: 'KeyV', windowsVirtualKeyCode: 86, modifiers: 2 }
      await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...v, commands: ['paste'] })
      await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...v })
      await app.waitFor(
        "document.querySelectorAll('.composer-attachment-tile').length === 2",
        'the pasted image beside the file',
      )
      // Send waits for the image's upload.
      await app.waitFor(
        "document.querySelector('.portal-composer-send')?.disabled === false",
        'the image uploaded',
      )
      await app.press('Enter')
      await app.waitFor(has('Read it.'), 'the reply')
      const request = world.requests().find(({ body }) => body['stream'] === true)
      expect(JSON.stringify(request?.body['messages']).includes('Shipping notes for Friday')).toBe(true)
      expect(JSON.stringify(request?.body['messages']).includes('image')).toBe(true)
    })
  } finally {
    world.close()
  }
}, 120_000)
