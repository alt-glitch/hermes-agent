/** A real shared home, OS preferences and renderer drag events. */
import { Database } from 'bun:sqlite'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, test } from 'bun:test'
import { field, isJsonArray, parseJson } from '@hermes/wire'
import { guard } from './conversation.e2e.test'
import { until, World } from './world'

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
    await reopened.eval("document.querySelector('button[aria-label=Filters]').focus()")
    await reopened.press('Enter')
    const reset =
      "[...document.querySelectorAll('[role=menuitem]')].find(e=>e.innerText.trim()==='Reset to defaults')"
    await reopened.waitFor(`!!(${reset})`, 'the reset action')
    await reopened.eval(`(${reset}).click()`)
    await reopened.waitFor(`${titles}==='Ordering C,Ordering B,Ordering A'`, 'recency order restored')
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
const figuresVisible =
  "document.querySelector('.session-figures')?.innerText === '42 · $1.23' && !document.querySelector('.portal-session-item time')"

test(`portal: customize chat row figures and preview across restart`, async () => {
  const w = await World.create([{ text: 'A documented response.' }])
  world = w
  w.seed('Why was the pipeline stopped?')
  const db = new Database(join(w.home, 'state.db'))
  try {
    db.run("UPDATE sessions SET title='Run review', input_tokens=30, output_tokens=12, actual_cost_usd=1.23")
  } finally {
    db.close()
  }
  const first = await w.launch()
  await guard(w, first, `figures-portal`, async () => {
    await first.waitFor("!!document.querySelector('.portal-session-item time')", 'the initial timestamp')
    await first.eval("document.querySelector('button[aria-label=Filters]').focus()")
    await first.press('Enter')
    const choose = async (label: string) => {
      const item = menuChoice(label)
      await first.waitFor(`!!(${item})`, label)
      await first.eval(`(${item}).click()`)
    }
    await choose('Inbox style')
    await first.waitFor(
      "document.querySelector('.session-card-preview')?.innerText==='Why was the pipeline stopped?'",
      'the preview',
    )
    await choose('Show')
    await choose('Tokens')
    await choose('Cost')
    await choose('Updated')
    await choose('Preview')
    await first.waitFor(
      figuresVisible + " && !document.querySelector('.session-card-preview')",
      'the selected row details',
    )
    // The renderer updates optimistically and serializes preference writes.
    // Require the last toggle on disk before guard kills the whole app.
    await until(
      async () => {
        const saved = field(parseJson(readFileSync(join(w.home, 'ui-preferences.json'), 'utf8')), 'values')
        const raw = field(saved, 'hermes.desktop.sidebarRowMeta')
        const details = typeof raw === 'string' ? parseJson(raw) : null
        return field(saved, 'hermes.desktop.sidebarCardRows') === 'true' &&
          isJsonArray(details) &&
          details.includes('tokens') &&
          details.includes('cost') &&
          !details.includes('updated') &&
          !details.includes('preview')
          ? true
          : null
      },
      10000,
      'the saved card and figures settings',
    )
  })
  const reopened = await w.launch()
  await guard(w, reopened, `figures-restored-portal`, async () => {
    await reopened.waitFor(
      figuresVisible +
        " && !!document.querySelector('.session-card') && !document.querySelector('.session-card-preview')",
      'the same settings after restart',
    )
  })
}, 120_000)
