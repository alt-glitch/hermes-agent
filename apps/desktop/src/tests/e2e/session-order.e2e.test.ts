/** A real shared home, OS preferences and renderer drag events. */
import { afterEach, test } from 'bun:test'
import { guard } from './conversation.e2e.test'
import { World } from './world'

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
