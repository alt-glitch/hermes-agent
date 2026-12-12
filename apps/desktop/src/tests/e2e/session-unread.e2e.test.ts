import { afterEach, test } from 'bun:test'
import { guard, sendPrompt } from './conversation.e2e.test'
import { World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const row = (title: string) =>
  `[...document.querySelectorAll('.portal-chat-row-main,.classic-session-title')].find(e=>e.innerText.trim()===${JSON.stringify(title)})`
const background = row('Waterfall summary')
const unread = `(${background})?.parentElement.dataset.unread`
const other = row('Already read')
const answer = Array.from({ length: 55 }, (_, i) => 'part' + i).join(' ')

for (const shell of ['classic', 'portal'] as const) {
  test(`${shell}: keep a background answer unread across restart and acknowledge it on open`, async () => {
    const w = await World.create([{ text: 'The old answer.' }, { text: answer, chunk_delay: 0.04 }], {
      aux: 'Waterfall summary',
    })
    world = w
    w.seed('Already read')
    const first = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    await guard(w, first, `unread-${shell}`, async () => {
      await sendPrompt(first, shell, 'Stream a new answer')
      await first.waitFor("document.body.innerText.includes('part2')", 'the answer starting')
      await first.waitFor(`!!(${other})`, 'the prior conversation')
      await first.eval(`(${other}).click()`)
      await first.waitFor("document.body.innerText.includes('The old answer.')", 'the prior answer')
      await first.waitFor(`${unread}==='true'`, 'background reply marked unread', 15000)
    })
    const again = await w.launch()
    await guard(w, again, `unread-restart-${shell}`, async () => {
      await again.waitFor(`${unread}==='true'`, 'unread flag after restarting')
      await again.eval(`(${background}).click()`)
      await again.waitFor(
        `document.body.innerText.includes('part54') && ${unread}==='false'`,
        'acknowledging the opened reply',
      )
      await again.eval(
        `(${background}).dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true,button:2}))`,
      )
      const item =
        "[...document.querySelectorAll('[role=menuitem]')].find(e=>e.innerText.trim()==='Mark as unread')"
      await again.waitFor(`!!(${item})`, 'explicit unread action')
      await again.eval(`(${item}).click()`)
      await again.waitFor(`${unread}==='true'`, 'an explicit unread mark on an open chat')
      await again.eval(`(${other}).click()`)
      await again.waitFor(
        `document.body.innerText.includes('The old answer.') && ${unread}==='true'`,
        'the explicit mark remained after leaving',
      )
    })
  }, 120000)
}
