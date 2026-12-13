/** A real shared home, OS preferences and renderer drag events. */
import { join } from 'node:path'
import { afterEach, expect, test } from 'bun:test'
import { guard } from './conversation.e2e.test'
import { World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const rows = `[...document.querySelectorAll('.portal-session-item')].filter(e=>e.innerText.includes('Ordering '))`
const titles = `${rows}.map(row=>row.querySelector('.portal-session-open').innerText.trim()).join(',')`
const transfer = (event: string, index: number) =>
  `(${rows})[${index}].dispatchEvent(new DragEvent('${event}',{bubbles:true,cancelable:true,dataTransfer:window.transfer}))`

test(`portal: reorder chats by dragging, restore after restart and reset ordering`, async () => {
  const w = await World.create([{ text: 'First' }, { text: 'Next' }, { text: 'Last' }])
  world = w
  w.seed('Ordering A')
  w.seed('Ordering B')
  w.seed('Ordering C')
  const first = await w.launch()
  await guard(w, first, `session-order-portal`, async () => {
    await first.waitFor(`${titles}==='Ordering C,Ordering B,Ordering A'`, 'most recent chats first')
    await first.eval('window.transfer = new DataTransfer(); true')
    await first.eval(transfer('dragstart', 2))
    await first.eval(transfer('dragover', 0))
    await first.waitFor(`(${rows})[0].dataset.orderTarget==='before'`, 'suggested insert position')
    await first.eval(transfer('drop', 0))
    await first.waitFor(`${titles}==='Ordering A,Ordering C,Ordering B'`, 'dragged order')
    await first.eval(
      `(${rows})[1].dispatchEvent(new KeyboardEvent('keydown', {key:'ArrowDown',altKey:true,bubbles:true,cancelable:true}))`,
    )
    await first.waitFor(`${titles}==='Ordering A,Ordering B,Ordering C'`, 'keyboard adjustment')
  })
  const reopened = await w.launch()
  await guard(w, reopened, `session-order-restored-portal`, async () => {
    await reopened.waitFor(`${titles}==='Ordering A,Ordering B,Ordering C'`, 'the order after relaunch')
    const filters = "document.querySelector('.portal-sidebar-filter-bar')"
    await reopened.waitFor(`!${filters}`, 'drag order alone adds no filter summary')
    await reopened.eval("document.querySelector('button[aria-label=Filters]').focus()")
    await reopened.press('Enter')
    const archived = menuChoice('Archived')
    await reopened.waitFor(`!!(${archived})`, 'the archived toggle')
    await reopened.eval(`(${archived}).click()`)
    await reopened.press('Escape')
    await reopened.waitFor(
      `${filters}?.innerText.includes('Archived') && !document.querySelector('[role=menu]')`,
      'active filters remain visible after closing the menu',
    )
    await reopened.screenshot(join(w.dir, 'active-chat-filters.png'))
    await reopened.click('.portal-sidebar-filter-bar button')
    await reopened.waitFor(
      `!${filters} && ${titles}==='Ordering A,Ordering B,Ordering C'`,
      'clearing a filter keeps the custom order',
    )
    // main's Reset to defaults clears the filters and the ordering choice, never a dragged order
    // (portal-filter-menu.tsx resetPortalSidebarFilters), so a dragged order alone offers no Reset.
    await reopened.eval("document.querySelector('button[aria-label=Filters]').focus()")
    await reopened.press('Enter')
    await reopened.waitFor(`!!(${menuChoice('Archived')})`, 'the filter menu')
    const reset =
      "[...document.querySelectorAll('[role=menuitem]')].find(e=>e.innerText.trim()==='Reset to defaults')"
    expect(await reopened.eval(`!(${reset})`)).toBe(true)
    await reopened.press('Escape')
    expect(await reopened.eval(titles)).toBe('Ordering A,Ordering B,Ordering C')
  })
}, 120_000)

const menuChoice = (label: string) =>
  `[...document.querySelectorAll('[role^="menuitem"]')].find(e=>e.innerText.trim()===${JSON.stringify(label)})`

test('portal: closing chat search restores keyboard focus to its toggle', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'chat-search-focus', async () => {
    const toggle = '[data-open-chat-search]'
    const input = '.portal-chat-search input'
    const focused = `document.activeElement.matches('${input}')`
    const closed = `document.activeElement.matches('${toggle}') && !document.querySelector('${input}')`
    await app.waitFor(`!!document.querySelector('${toggle}')`, 'search toggle')
    await app.click(toggle)
    await app.waitFor(focused, 'search focused')
    await app.type('catalog')
    await app.press('Escape')
    await app.waitFor(`${focused} && document.activeElement.value===''`, 'Escape clears a query first')
    await app.press('Escape')
    await app.waitFor(closed, 'second Escape restores focus')
    await app.press('Enter')
    await app.waitFor(focused, 'keyboard can reopen search')
    await app.type('catalog')
    await app.click('.portal-chat-search-clear')
    await app.waitFor(closed, 'clear button closes and restores focus')
  })
}, 120_000)
