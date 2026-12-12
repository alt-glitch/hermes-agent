/** Entering a second chat must not replace a first chat's draft or its attachments. */
import { afterEach, expect, test } from 'bun:test'
import { once } from 'node:events'
import { guard, sendPrompt } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const box = '[data-pane-active="true"] [data-composer-input]'
const tabs = '[data-pane-active] [role="tab"]'
const count = "document.querySelectorAll('" + tabs + "').length"
const content = "document.querySelector('" + box + "')?.textContent"
const chord = async (app: AppWindow, letter: string, shift = false) => {
  const key = {
    key: letter,
    code: 'Key' + letter.toUpperCase(),
    modifiers: shift ? 10 : 2,
    windowsVirtualKeyCode: letter.toUpperCase().charCodeAt(0),
  }
  await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...key })
  await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...key })
}

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: chat tabs keep unsent files, reopen, split and restore after restart`, async () => {
    const w = await World.create([{ text: 'Delivered in the second tab.' }], { aux: 'Second tab' })
    world = w
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    const first = '[role="tab"][aria-label="Unsent draft"]'
    const attachment = 'document.querySelector(".composer-attachment")?.textContent.includes("draft.txt")'
    await guard(w, app, 'chat-tabs-' + shell, async () => {
      await app.waitFor(`!!document.querySelector('${box}')`, 'new chat')
      await app.eval(`document.querySelector('${box}').focus()`)
      await app.type('Unsent draft')
      await app.eval(`{
        const data=new DataTransfer()
        data.items.add(new File(['keep this'],'draft.txt',{type:'text/plain'}))
        document.querySelector('${box}').dispatchEvent(new DragEvent('drop',{dataTransfer:data,bubbles:true,cancelable:true}))
      }`)
      await app.waitFor(attachment, 'staged file')
      await app.click('.' + shell + '-tab-new')
      await app.waitFor(
        `${count}===2 && ${content}==='' && !document.querySelector('.composer-attachment')`,
        'separate empty tab',
      )
      await chord(app, 't')
      expect(await app.eval(count)).toBe(2)
      await sendPrompt(app, shell, 'Only this message')
      await app.waitFor(
        "document.querySelector('.response-text')?.innerText.includes('Delivered in the second tab.') && !document.querySelector('[aria-label=Stop]')",
        'reply',
      )
      const active = await app.eval<string>('location.hash')
      await app.eval(`location.hash = '#/profiles'`)
      await app.waitFor('!!document.querySelector(".overlay-page, .overlay-backdrop")', 'profile overlay')
      await app.press('Escape')
      await app.waitFor(
        `location.hash === ${JSON.stringify(active)} && document.querySelector('.response-text')?.innerText.includes('Delivered')`,
        'overlay returned to the same chat',
      )
      await app.click(first)
      await app.waitFor(`${content}==='Unsent draft' && ${attachment}`, 'first draft still present')
      await chord(app, 'w')
      await app.waitFor(
        `${count}===1 && document.querySelector('.response-text')?.innerText.includes('Delivered')`,
        'native close fronted second tab',
      )
      await chord(app, 't', true)
      await app.waitFor(`${count}===2 && ${content}==='Unsent draft' && ${attachment}`, 'reopened closed tab')
      await app.eval(
        `document.querySelector('${first}').dispatchEvent(new MouseEvent('contextmenu',{button:2,bubbles:true,cancelable:true}))`,
      )
      const item = `[...document.querySelectorAll('[role=menuitem]')].find(el=>el.textContent.includes('Columns'))`
      await app.waitFor(`!!(${item})`, 'split menu')
      await app.eval(`(${item}).click()`)
      await app.waitFor(
        "document.querySelectorAll('[data-composer-input]').length===2 && !!document.querySelector('.chat-split-edge')",
        'split',
      )
      await app.waitFor(
        `document.querySelector('.response-text')?.innerText.includes('Delivered') && ${attachment}`,
        'two different views',
      )
      await app.eval(`document.querySelector('${first}').click()`)
      await app.waitFor(`${content}==='Unsent draft'`, 'first pane active')
      if (!app.process) throw new Error('Missing Electron process')
      const exited = once(app.process, 'exit')
      await app.eval("window.hermes.send('app.quit')")
      expect((await exited)[0]).toBe(0)
    })
    const next = await w.launch()
    await guard(w, next, 'tabs-restored-' + shell, async () => {
      await next.waitFor(
        `document.querySelectorAll('[data-composer-input]').length===2 && ${attachment} && !!document.querySelector('${first}')`,
        'both panes and first draft restored',
      )
      await next.waitFor(
        `document.querySelector('.response-text')?.innerText.includes('Delivered')`,
        'second chat restored',
      )
      await next.click(first + ' button')
      await next.waitFor(`${count}===1 && !document.querySelector('.chat-split')`, 'empty split removed')
    })
  }, 120000)
}
