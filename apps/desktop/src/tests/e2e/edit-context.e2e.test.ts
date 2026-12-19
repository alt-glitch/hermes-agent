/**
 * The right-click menu in the real app (menus/edit-context.tsx, main's app-context-menu): a right
 * click in the composer opens Cut, Copy, Paste and Select all; Select all selects the composer's text
 * and nothing else; Copy then puts it on the clipboard through Chromium's own command. (The spell
 * checker's rows need Chromium's dictionaries, which it downloads and this host cannot: the rows are
 * checked by the renderer property test, and main's `context-menu` params reach the page as
 * `edit.spelling` wherever a dictionary is installed.)
 */
import { afterEach, expect, test } from 'bun:test'

import { guard } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const TEXTBOX = '[data-composer-input]'
const MENU = '.edit-context-menu'

const labels = (window: AppWindow): Promise<string[]> =>
  window.eval(`[...document.querySelectorAll('${MENU} .menu-item')].map(e => e.textContent.trim())`)

/** A real right click (Chromium makes the contextmenu event and main's context-menu params). */
const rightClick = async (window: AppWindow, selector: string): Promise<void> => {
  const point = await window.eval<{ x: number; y: number }>(`(() => {
    const box = document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect()
    return { x: box.x + 12, y: box.y + box.height / 2 }
  })()`)
  for (const type of ['mouseMoved', 'mousePressed', 'mouseReleased'])
    await window.page.call('Input.dispatchMouseEvent', {
      type,
      button: 'right',
      buttons: type === 'mousePressed' ? 2 : 0,
      clickCount: 1,
      ...point,
    })
}

const choose = (window: AppWindow, label: string): Promise<boolean> =>
  window.eval(`(() => {
    const item = [...document.querySelectorAll('${MENU} .menu-item')].find(e => e.textContent.trim() === ${JSON.stringify(label)})
    if (!item) return false
    item.click()
    return true
  })()`)

test('portal: the composer’s right-click menu edits the composer only', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'edit-context', async () => {
    await app.waitFor(`!!document.querySelector(${JSON.stringify(TEXTBOX)})`, 'the composer', 60_000)
    await app.eval(`document.querySelector(${JSON.stringify(TEXTBOX)}).focus()`)
    await app.type('world peace')
    await rightClick(app, TEXTBOX)
    await app.waitFor(`!!document.querySelector('${MENU}')`, 'the menu')
    // Nothing is selected: Cut and Copy are greyed out, Paste never is.
    const disabled = await app.eval<string[]>(
      `[...document.querySelectorAll('${MENU} .menu-item[data-disabled]')].map(e => e.textContent.trim())`,
    )
    expect(disabled).toEqual(['Cut', 'Copy'])
    expect((await labels(app)).slice(-4)).toEqual(['Cut', 'Copy', 'Paste', 'Select all'])
    expect(await choose(app, 'Select all')).toBe(true)
    await app.waitFor(`!document.querySelector('${MENU}')`, 'the menu to close')
    await app.waitFor(
      `document.activeElement?.matches(${JSON.stringify(TEXTBOX)}) && window.getSelection().toString() === 'world peace'`,
      'the composer text selected',
    )
    await rightClick(app, TEXTBOX)
    await app.waitFor(`!!document.querySelector('${MENU}')`, 'the menu again')
    expect(await choose(app, 'Copy')).toBe(true)
    await app.waitFor(
      `window.hermes.invoke('clipboard.readText').then(text => text === 'world peace')`,
      'the copy on the clipboard',
    )
  })
}, 120_000)
