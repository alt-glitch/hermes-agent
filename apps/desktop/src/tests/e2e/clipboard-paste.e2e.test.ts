/**
 * A paste that arrives empty attaches the clipboard's image (main's pasteClipboardImage({ silent }),
 * da5484b61f): under WSL2 a Windows screenshot pastes with neither files nor text, and main reads the
 * image itself. Here the real app, the real clipboard and the real backend: an image on the clipboard,
 * an empty paste into the composer, and the image is attached once, with no error. (An empty
 * clipboard answering null is tests/integration/clipboard-image.test.ts.)
 */

import { afterEach, expect, test } from 'bun:test'

import { guard } from './conversation.e2e.test'
import { World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const PNG =
  'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='
const input = "document.querySelector('[data-pane-active=true] [data-composer-input]')"
const emptyPaste = `${input}.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: new DataTransfer() }))`

test('portal: an empty paste attaches the image on the clipboard', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'clipboard-paste', async () => {
    await app.waitFor(`!!${input}`, 'the composer')
    await app.eval(`${input}.focus()`)
    await app.eval(`window.hermes.invoke('clipboard.writeImage', { dataUrl: ${JSON.stringify(PNG)} })`)
    await app.eval(emptyPaste)
    await app.waitFor(
      "[...document.querySelectorAll('.composer-attachment')].some(e => e.innerText.includes('clipboard.png'))",
      'the pasted image attached',
    )
    expect(await app.eval("document.querySelectorAll('.composer-attachment').length")).toBe(1)
    expect(await app.eval("!!document.querySelector('.composer-attachments [role=alert]')")).toBe(false)
  })
}, 120_000)
