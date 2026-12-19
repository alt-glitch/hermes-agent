/**
 * The right-click menu in the real app (menus/edit-context.tsx, main's app-context-menu): a right
 * click in the composer opens Cut, Copy, Paste and Select all, with the spell checker's suggestions
 * for a misspelled word under the pointer (main's `context-menu` params, pushed as `edit.spelling`);
 * Select all selects the composer's text and nothing else; Copy then puts it on the clipboard through
 * Chromium's own command.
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
    await app.type('wrold peace')
    await rightClick(app, TEXTBOX)
    await app.waitFor(`!!document.querySelector('${MENU}')`, 'the menu')
    // Nothing is selected: Cut and Copy are greyed out, Paste never is.
    const disabled = await app.eval<string[]>(
      `[...document.querySelectorAll('${MENU} .menu-item[data-disabled]')].map(e => e.textContent.trim())`,
    )
    expect(disabled).toEqual(['Cut', 'Copy'])
    // The spell checker's word under the pointer arrives after the menu opened.
    await app.waitFor(
      `[...document.querySelectorAll('${MENU} .menu-item')].some(e => e.textContent.trim() === 'Add to dictionary')`,
      'the spelling rows',
    )
    expect((await labels(app)).slice(-4)).toEqual(['Cut', 'Copy', 'Paste', 'Select all'])
    expect(await choose(app, 'Select all')).toBe(true)
    await app.waitFor(`!document.querySelector('${MENU}')`, 'the menu to close')
    await app.waitFor(
      `document.activeElement?.matches(${JSON.stringify(TEXTBOX)}) && window.getSelection().toString() === 'wrold peace'`,
      'the composer text selected',
    )
    await rightClick(app, TEXTBOX)
    await app.waitFor(`!!document.querySelector('${MENU}')`, 'the menu again')
    expect(await choose(app, 'Copy')).toBe(true)
    await app.waitFor(
      `window.hermes.invoke('clipboard.readText').then(text => text === 'wrold peace')`,
      'the copy on the clipboard',
    )
  })
}, 120_000)
