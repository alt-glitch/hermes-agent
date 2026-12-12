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

const rows = `[...document.querySelectorAll('.classic-session-row, .portal-chat-row')].filter(e=>e.innerText.includes('Ordering '))`
const titles = `${rows}.map(row=>row.querySelector('.classic-session-title,.portal-chat-row-main').innerText.trim()).join(',')`
const transfer = (event: string, index: number) =>
  `(${rows})[${index}].dispatchEvent(new DragEvent('${event}',{bubbles:true,cancelable:true,dataTransfer:window.transfer}))`

for (const shell of ['classic', 'portal'] as const) {
  test(`${shell}: reorder chats by dragging, restore after restart and reset ordering`, async () => {
    const w = await World.create([{ text: 'First' }, { text: 'Next' }, { text: 'Last' }])
    world = w
    w.seed('Ordering A')
    w.seed('Ordering B')
    w.seed('Ordering C')
    const first = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    await guard(w, first, `session-order-${shell}`, async () => {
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
    await guard(w, reopened, `session-order-restored-${shell}`, async () => {
      await reopened.waitFor(`${titles}==='Ordering A,Ordering B,Ordering C'`, 'the order after relaunch')
      await reopened.eval("document.querySelector('button[aria-label=Filters]').focus()")
      await reopened.press('Enter')
      const reset =
        "[...document.querySelectorAll('[role=menuitem]')].find(e=>e.innerText.trim()==='Reset to defaults')"
      await reopened.waitFor(`!!(${reset})`, 'the reset action')
      await reopened.eval(`(${reset}).click()`)
      await reopened.waitFor(`${titles}==='Ordering C,Ordering B,Ordering A'`, 'recency order restored')
    })
  }, 120_000)
}

const menuChoice = (label: string) =>
  `[...document.querySelectorAll('[role^="menuitem"]')].find(e=>e.innerText.trim()===${JSON.stringify(label)})`
const figuresVisible =
  "document.querySelector('.session-figures')?.innerText === '42 · $1.23' && !document.querySelector('.classic-session-row time, .portal-chat-row time')"

for (const shell of ['classic', 'portal'] as const) {
  test(`${shell}: customize chat row figures and preview across restart`, async () => {
    const w = await World.create([{ text: 'A documented response.' }])
    world = w
    w.seed('Why was the pipeline stopped?')
    const db = new Database(join(w.home, 'state.db'))
    try {
      db.run(
        "UPDATE sessions SET title='Run review', input_tokens=30, output_tokens=12, actual_cost_usd=1.23",
      )
    } finally {
      db.close()
    }
    const first = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    await guard(w, first, `figures-${shell}`, async () => {
      await first.waitFor(
        "!!document.querySelector('.classic-session-row time, .portal-chat-row time')",
        'the initial timestamp',
      )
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
    await guard(w, reopened, `figures-restored-${shell}`, async () => {
      await reopened.waitFor(
        figuresVisible +
          " && !!document.querySelector('.session-card') && !document.querySelector('.session-card-preview')",
        'the same settings after restart',
      )
    })
  }, 120_000)
}
