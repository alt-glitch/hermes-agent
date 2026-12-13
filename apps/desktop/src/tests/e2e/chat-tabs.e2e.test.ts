/** Entering a second chat must not replace a first chat's draft or its attachments. */
import { afterEach, expect, test } from 'bun:test'
import { execFileSync } from 'node:child_process'
import { once } from 'node:events'
import { copyFileSync, mkdirSync, renameSync } from 'node:fs'
import { join } from 'node:path'
import { guard, sendPrompt } from './conversation.e2e.test'
import { HERMES, World, type AppWindow } from './world'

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

test('portal: a stale tab cannot displace a selected unsent draft after restart', async () => {
  const w = await World.create([])
  world = w
  const first = await w.launch()
  await guard(w, first, 'tab-restore-setup', async () => {
    await first.waitFor(`!!document.querySelector('${box}')`, 'fresh draft')
    await first.eval(`document.querySelector('${box}').focus()`)
    await first.type('First draft')
    await first.chord('T') // main: no + in the portal strip; Mod+T opens a chat tab
    await first.waitFor(`${count}===2 && ${content}===''`, 'another draft')
    await first.eval(`document.querySelector('${box}').focus()`)
    await first.type('Selected draft')
    await first.waitFor(`${content}==='Selected draft'`, 'selected text')
    // An interrupted migration left one obsolete entry before the selected draft.
    await first.eval(`(() => {
      const key = 'hermes.desktop.tabs.v1:local/default'
      const state = JSON.parse(localStorage.getItem(key))
      const strip = state.groups[state.focus]
      strip.tabs.splice(1, 0, {profile:'retired', chat:{draft:'broken'}})
      strip.selected++
      localStorage.setItem(key, JSON.stringify(state))
    })()`)
    if (!first.process) throw new Error('Missing Electron process')
    const exited = once(first.process, 'exit')
    await first.eval("window.hermes.send('app.quit')")
    expect((await exited)[0]).toBe(0)
  })
  const next = await w.launch()
  await guard(w, next, 'tab-restore-recovered', async () => {
    await next.waitFor(`${count}===2 && ${content}==='Selected draft'`, 'selected draft restored')
    await next.click(tabs)
    await next.waitFor(`${content}==='First draft'`, 'other draft still available')
  })
}, 120_000)

test(`portal: chat tabs keep unsent files, reopen, split and restore after restart`, async () => {
  const w = await World.create([{ text: 'Delivered in the second tab.' }], { aux: 'Second tab' })
  world = w
  const app = await w.launch()
  const first = '[role="tab"][aria-label="Unsent draft"]'
  const attachment = 'document.querySelector(".composer-attachment")?.textContent.includes("draft.txt")'
  await guard(w, app, 'chat-tabs-portal', async () => {
    await app.waitFor(`!!document.querySelector('${box}')`, 'new chat')
    await app.eval(`document.querySelector('${box}').focus()`)
    await app.type('Unsent draft')
    await app.eval(`{
        const data=new DataTransfer()
        data.items.add(new File(['keep this'],'draft.txt',{type:'text/plain'}))
        document.querySelector('${box}').dispatchEvent(new DragEvent('drop',{dataTransfer:data,bubbles:true,cancelable:true}))
      }`)
    await app.waitFor(attachment, 'staged file')
    await app.chord('T') // main: no + in the portal strip; Mod+T opens a chat tab
    await app.waitFor(
      `${count}===2 && ${content}==='' && !document.querySelector('.composer-attachment')`,
      'separate empty tab',
    )
    await chord(app, 't')
    expect(await app.eval(count)).toBe(2)
    await sendPrompt(app, 'Only this message')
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
  await guard(w, next, 'tabs-restored-portal', async () => {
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

test('portal: each chat restores its files and live terminal without opening a new shell on restart', async () => {
  const w = await World.create([{ text: 'First reply.' }, { text: 'Second reply.' }])
  world = w
  const app = await w.launch()
  const first = '.portal-tab:nth-child(1)'
  const second = '.portal-tab:nth-child(2)'
  const files = "!!document.querySelector('.workspace-panel')"
  const live = "!!document.querySelector('.workspace-terminal:not([hidden]) [data-terminal-status=live]')"
  const hidden = "!document.querySelector('.workspace-panel, .workspace-terminal:not([hidden])')"
  await guard(w, app, 'chat-panel', async () => {
    await app.waitFor(`!!document.querySelector('${box}')`, 'new chat')
    await app.click('button[aria-label="Show right sidebar"]')
    await app.click('.workspace-panel button:has(.codicon-terminal)')
    await app.waitFor(live, 'first terminal')
    await sendPrompt(app, 'Keep this project open')
    await app.waitFor("document.body.innerText.includes('First reply.')", 'first chat')
    await app.chord('T') // main: no + in the portal strip; Mod+T opens a chat tab
    await app.waitFor(count + '===2 && ' + files + ' && ' + live, 'new chat inherits open tools')
    await app.click('button[aria-label="Hide terminal"]')
    await app.click('button[aria-label="Hide right sidebar"]')
    await sendPrompt(app, 'Keep this one closed')
    await app.waitFor("document.body.innerText.includes('Second reply.') && " + hidden, 'second chat')
    await app.click(first)
    await app.waitFor(files + ' && ' + live, 'first chat tools')
    expect(await app.eval("document.querySelectorAll('.workspace-terminal [role=tab]').length")).toBe(1)
    await app.screenshot(join(w.dir, 'chat-panel.png'))
    await app.click(second)
    await app.waitFor(hidden, 'explicitly closed tools')
    if (!app.process) throw new Error('Missing Electron process')
    const exited = once(app.process, 'exit')
    await app.eval("window.hermes.send('app.quit')")
    expect((await exited)[0]).toBe(0)
  })
  const again = await w.launch()
  await guard(w, again, 'chat-panel-restored', async () => {
    await again.waitFor(
      "document.body.innerText.includes('Second reply.') && " + hidden,
      'closed after restart',
    )
    await again.click(first)
    await again.waitFor(files, 'reopened files')
    expect(await again.eval("!!document.querySelector('.workspace-xterm')")).toBe(false)
    await again.click(second)
    await again.waitFor(hidden, 'still closed after restart')
  })
}, 120_000)

test('portal: search overflowing chat tabs, close a result and restore a draft', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'tab-overflow', async () => {
    const labels = ['Hidden note', 'A second note', 'East', 'South', 'North', 'West', 'Last']
    await app.waitFor(`!!document.querySelector('${box}')`, 'new chat')
    // The lone tab keeps the full Portal title slot even when its own label is short.
    expect(await app.eval("document.querySelector('.portal-tab').getBoundingClientRect().width")).toBe(176)
    for (const [index, label] of labels.entries()) {
      if (index > 0) {
        await app.chord('T') // main: no + in the portal strip; Mod+T opens a chat tab
        await app.waitFor(`${count}===${index + 1} && ${content}===''`, 'new tab')
      }
      await app.eval(`document.querySelector('${box}').focus()`)
      await app.type(label)
      await app.waitFor(`${content}===${JSON.stringify(label)}`, label)
    }
    const menu = '.portal-tab-overflow-menu'
    const trigger = '.portal-tab-overflow-chip'
    const open = async () => {
      await app.click(trigger)
      await app.waitFor(`document.activeElement.matches('${menu} input')`, 'tab search focus')
    }
    await app.waitFor(`!!document.querySelector('${trigger}')`, 'more tabs')
    await open()
    await app.type('hidDEN')
    await app.waitFor(`document.querySelectorAll('${menu} [role=option]').length===1`, 'matching draft')
    await app.screenshot(join(w.dir, 'tab-overflow.png'))
    await app.press('Enter')
    await app.waitFor(`${content}==='Hidden note' && !document.querySelector('${menu}')`, 'picked hidden tab')
    await open()
    await app.type('second')
    await app.waitFor(`document.querySelectorAll('${menu} [role=option]').length===1`, 'second draft')
    await app.click(menu + ' [role=option] button')
    await app.waitFor(`${count}===6 && ${content}==='Hidden note'`, 'only the result closed')
    await app.press('Escape')
    await open()
    await app.click(menu + ' .portal-tab-close-all')
    await app.waitFor(
      `${count}===1 && ${content}==='' && !document.querySelector('${trigger}')`,
      'empty group',
    )
    await chord(app, 't', true)
    await app.waitFor(`${content}==='Last'`, 'reopened draft from the group')
  })
}, 120_000)

export const unsavedChat = async (app: AppWindow, text: string) => {
  await app.waitFor(`!!document.querySelector('${box}')`, 'chat editor')
  await app.eval(`(() => {
    const set=Storage.prototype.setItem
    window.storageFull=true
    Storage.prototype.setItem=function(key,value) {
      if (window.storageFull && key.startsWith('hermes.desktop.draft.v1:'))
        throw new DOMException('Full', 'QuotaExceededError')
      return set.call(this,key,value)
    }
    document.querySelector('${box}').focus()
  })()`)
  await app.type(text)
  await app.waitFor("!!document.querySelector('.composer-unsaved')", 'unsaved chat alert')
}

export const draftDecision = async (app: AppWindow, label: string) => {
  await app.eval(
    `Array.from(document.querySelectorAll('.app-dialog button')).find(el=>el.textContent.trim()===${JSON.stringify(label)}).click()`,
  )
}

test('portal: a tab, reload and quit all protect unsaved chat text', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'chat-unsaved-exit', async () => {
    await unsavedChat(app, 'Words waiting to save')
    const dialog = "document.querySelector('.app-dialog')"
    const review = () =>
      app.waitFor(dialog + "?.textContent.includes('Words waiting to save')", 'review unsaved prompt', 5000)
    await chord(app, 'w')
    await review()
    await draftDecision(app, 'Keep editing')
    await app.waitFor(`!${dialog} && ${content}==='Words waiting to save'`, 'kept unsaved text')
    await app.eval('location.reload()')
    await review()
    await draftDecision(app, 'Save all')
    await app.waitFor(`!!${dialog}?.querySelector('[role=alert]')`, 'save failed without closing')
    await draftDecision(app, 'Keep editing')
    await app.waitFor(`!${dialog}`, 'return to the draft')
    await app.eval("window.hermes.send('app.quit')")
    await review()
    await app.eval('window.storageFull=false')
    await draftDecision(app, 'Save all')
    await app.waitFor(
      `!${dialog} && !document.querySelector('.composer-unsaved') && ${content}==='Words waiting to save'`,
      'the save succeeded',
    )
    await app.eval('window.storageFull=true')
    await app.eval(`document.querySelector('${box}').focus()`)
    await app.type(' plus more')
    await chord(app, 'w')
    await review()
    await draftDecision(app, 'Discard changes')
    await app.waitFor(`!${dialog} && ${content}==='Words waiting to save'`, 'discard only unsaved changes')
    expect(w.requests()).toHaveLength(0)
  })
})

const option = (name: string) =>
  `[...document.querySelectorAll('[role=menuitem]')].find(item=>item.textContent.trim()===${JSON.stringify(name)})`

test('portal: New chat splits to the chosen side with the current agent and preserves its draft', async () => {
  const w = await World.create([{ text: 'Only scout answers.' }])
  world = w
  const scout = join(w.home, 'profiles', 'scout')
  mkdirSync(scout, { recursive: true })
  for (const file of ['config.yaml', '.env']) copyFileSync(join(w.home, file), join(scout, file))
  const app = await w.launch()
  await guard(w, app, 'split-new-agent', async () => {
    const start = '.portal-agent-group[aria-label^=Scout] button:has(.codicon-add)'
    await app.waitFor(`!!document.querySelector('${start}')`, 'named agent')
    await app.click(start)
    await app.waitFor(
      "!!document.querySelector('.portal-agent-group[aria-label^=Scout] .portal-chat-row-draft')",
      'agent draft',
    )
    await app.eval(`document.querySelector('${box}').focus()`)
    await app.type('Unsent for scout')
    await app.eval(
      "document.querySelector('.portal-new-session-main').dispatchEvent(new MouseEvent('contextmenu',{button:2,bubbles:true,cancelable:true,clientX:270,clientY:118}))",
    )
    await app.waitFor(`!!(${option('Open in split')})`, 'New chat split submenu')
    await app.eval(`(${option('Open in split')}).focus()`)
    await app.press('ArrowRight')
    await app.waitFor(`!!(${option('Left')})`, 'split directions')
    expect(
      await app.eval("[...document.querySelectorAll('[role=menuitem]')].map(item=>item.textContent.trim())"),
    ).toEqual(['Open in split', 'Right', 'Down', 'Left', 'Up'])
    await app.screenshot(join(w.dir, 'new-chat-split-menu.png'))
    await app.eval(`(${option('Left')}).click()`)
    await app.waitFor(
      `${count}===2 && ${content}==='' && document.activeElement===document.querySelector('${box}')`,
      'fresh focused pane',
    )
    expect(
      await app.eval("[...document.querySelectorAll('[data-composer-input]')].map(node=>node.textContent)"),
    ).toEqual(['', 'Unsent for scout'])
    await sendPrompt(app, 'Only send this')
    await app.waitFor(
      "location.hash.includes('profile=scout') && document.body.innerText.includes('Only scout answers.')",
      'same agent owns the left pane',
    )
    expect(
      await app.eval("document.querySelector('[data-pane-active=false] [data-composer-input]')?.textContent"),
    ).toBe('Unsent for scout')
  })
}, 120_000)

test('portal: drag New chat to an edge, another pane composer or a tab slot and cancel safely', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'drag-new-chat', async () => {
    const start = '.portal-new-session-main'
    const point = (selector: string, x = 0.5, y = 0.5) =>
      app.eval<{ x: number; y: number }>(
        `(()=>{const box=document.querySelector('${selector}').getBoundingClientRect();return {x:box.left+box.width*${x},y:box.top+box.height*${y}}})()`,
      )
    const mouse = (type: 'mousePressed' | 'mouseMoved' | 'mouseReleased', at: { x: number; y: number }) =>
      app.page.call('Input.dispatchMouseEvent', {
        type,
        ...at,
        button: 'left',
        buttons: type === 'mouseReleased' ? 0 : 1,
        clickCount: 1,
      })
    const drag = async (to: { x: number; y: number }) => {
      await mouse('mousePressed', await point(start))
      await mouse('mouseMoved', to)
    }
    await app.waitFor(`!!document.querySelector('${box}')`, 'first draft')
    await app.eval(`document.querySelector('${box}').focus()`)
    await app.type('Preserve me')
    const source = await point(start)
    await mouse('mousePressed', source)
    await app.press('Escape')
    await mouse('mouseReleased', source)
    expect(await app.eval(`${count}===1 && ${content}==='Preserve me'`)).toBe(true)
    const edge = await point('.portal-stage', 0.98)
    await drag(edge)
    const hint = "document.querySelector('[data-new-chat-drop]')"
    await app.waitFor(`${hint}?.dataset.newChatDrop==='right'`, 'right edge preview')
    await app.screenshot(join(w.dir, 'new-chat-edge.png'))
    expect(
      await app.eval(
        "document.querySelector('.new-chat-ghost').getBoundingClientRect().right<=window.innerWidth",
      ),
    ).toBe(true)
    await app.press('Escape')
    await mouse('mouseReleased', edge)
    await app.waitFor(`!${hint} && ${content}==='Preserve me'`, 'cancelled drag')
    expect(await app.eval(count)).toBe(1)
    const outside = await point('.portal-chats-title')
    await drag(outside)
    await mouse('mouseReleased', outside)
    await drag(edge)
    await mouse('mouseReleased', edge)
    await app.waitFor(
      `${count}===2 && !!document.querySelector('.chat-split-edge') && ${content}===''`,
      'new right pane',
    )
    const original = await point('[data-pane-active=false] .portal-composer')
    await drag(original)
    await mouse('mouseReleased', original)
    await app.waitFor(
      `${count}===3 && document.querySelectorAll('.chat-split-edge').length===1 && ${content}===''`,
      'stack on composer',
    )
    const before = await point('[data-pane-active=true] [role=tab]', 0.1)
    await drag(before)
    await mouse('mouseReleased', before)
    await app.waitFor(
      `${count}===4 && document.querySelector('[data-pane-active=true] [role=tab]')?.ariaSelected==='true'`,
      'insert before first tab',
    )
    await app.click('[role=tab][aria-label="Preserve me"]')
    await app.waitFor(`${content}==='Preserve me'`, 'unmodified draft')
    await drag({ ...source, x: source.x + 2 })
    await mouse('mouseReleased', source)
    await app.waitFor(`${count}===5 && ${content}===''`, 'ordinary click after cancellation')
  })
}, 120_000)

test('portal: a failed agent listing preserves hidden drafts across reload until retry', async () => {
  const w = await World.create([])
  world = w
  const scout = join(w.home, 'profiles', 'scout')
  mkdirSync(scout, { recursive: true })
  for (const file of ['config.yaml', '.env']) copyFileSync(join(w.home, file), join(scout, file))
  const app = await w.launch()
  await guard(w, app, 'agent-list-reload', async () => {
    const start = '.portal-agent-group[aria-label^=Scout] button:has(.codicon-add)'
    await app.waitFor(`!!document.querySelector('${start}')`, 'named agent')
    await app.click(start)
    await app.waitFor(
      "!!document.querySelector('.portal-agent-group[aria-label^=Scout] .portal-chat-row-draft')",
      'named draft',
    )
    await app.eval(`document.querySelector('${box}').focus()`)
    await app.type('Private to scout')
    await app.waitFor(`${content}==='Private to scout'`, 'saved draft')
    await app.page.call('Page.enable', {})
    const injected = await app.page.call('Page.addScriptToEvaluateOnNewDocument', {
      source: `(() => {
      const send = WebSocket.prototype.send
      WebSocket.prototype.send = function (raw) {
        const frame = JSON.parse(raw)
        if (frame.method === 'hello') {
          const greeted = ({data}) => {
            const response = JSON.parse(data)
            if (response.id !== frame.id) return
            this.removeEventListener('message', greeted)
            if (response.result?.profile === 'scout') window.scoutReady = true
          }
          this.addEventListener('message', greeted)
        }
        if (frame.method === 'profiles.list' && window.allowRoster === 'incomplete') {
          const result = {serving:'default',profiles:[]}
          queueMicrotask(() => this.dispatchEvent(new MessageEvent('message', {
            data: JSON.stringify({jsonrpc:'2.0',id:frame.id,result})
          })))
          return
        }
        if (frame.method === 'profiles.list' && !window.allowRoster) {
          window.failedRoster = true
          frame.method = 'profiles.unavailable'
          return send.call(this, JSON.stringify(frame))
        }
        return send.call(this, raw)
      }
    })()`,
    })
    expect(injected['error']).toBeUndefined()
    await app.page.call('Page.reload', {})
    await app.waitFor(`window.failedRoster && !!document.querySelector('${box}')`, 'available home chat')
    const stored =
      "JSON.parse(localStorage.getItem('hermes.desktop.tabs.v1:local/default')).groups.flatMap(g=>g.tabs.map(t=>t.profile))"
    expect(await app.eval(stored)).toContain('scout')
    expect(await app.eval(content)).toBe('')
    await app.eval(`document.querySelector('${box}').focus()`)
    await app.type('New home draft')
    await app.waitFor(`${content}==='New home draft'`, 'new draft')
    await app.eval("window.allowRoster = 'incomplete'")
    const retry = '.portal-chats-panel [role=alert] button'
    await app.waitFor(`!!document.querySelector('${retry}')`, 'retry agent list')
    await app.screenshot(join(w.dir, 'roster-unavailable.png'))
    await app.click(retry)
    expect(await app.eval(stored)).toContain('scout')
    await app.eval('window.allowRoster = true')
    await app.click(retry)
    await app.waitFor(`${count}===2 && ${content}==='New home draft'`, 'draft preserved during recovery')
    await app.click('[role=tab][aria-label="Private to scout"]')
    await app.waitFor(`${content}==='Private to scout'`, 'agent draft restored')
    expect(await app.eval(stored)).toEqual(['scout', 'default'])
    // The draft is local. The named profile may still be attaching when it appears.
    await app.waitFor('window.scoutReady', 'restored draft connected to scout')
  })
}, 120_000)

test('portal: a vanished session restores an unsent message into a fresh draft with Undo', async () => {
  const w = await World.create([{ text: 'Prior answer.' }, { text: 'A new conversation.' }])
  world = w
  w.seed('Temporary conversation')
  const app = await w.launch()
  const row =
    "[...document.querySelectorAll('.portal-session-open')].find(n=>n.innerText.trim()==='Temporary conversation')"
  const saved =
    "JSON.parse(localStorage.getItem('hermes.desktop.tabs.v1:local/default')).groups[0].tabs[0].chat"
  const file = "document.querySelector('.composer-attachment')?.textContent.includes('saved.txt')"
  let id = ''
  let expired = ''
  await guard(w, app, 'draft-before-vanishing', async () => {
    await app.waitFor(`!!(${row})`, 'temporary session')
    await app.eval(`(${row}).click()`)
    await app.waitFor("document.body.innerText.includes('Prior answer.')", 'original answer')
    id = await app.eval<string>(saved + '.session')
    expect(id).toBeTruthy()
    await app.eval(`document.querySelector('${box}').focus()`)
    await app.type('Unsent note')
    await app.eval(`{
      const data=new DataTransfer()
      data.items.add(new File(['survived'],'saved.txt',{type:'text/plain'}))
      document.querySelector('${box}').dispatchEvent(new DragEvent('drop',{dataTransfer:data,bubbles:true,cancelable:true}))
    }`)
    await app.waitFor(`${content}==='Unsent note' && ${file}`, 'unsent draft and upload')
    await app.eval(`{
      const data=new DataTransfer()
      data.items.add(new File(['removed'],'expired.txt',{type:'text/plain'}))
      document.querySelector('${box}').dispatchEvent(new DragEvent('drop',{dataTransfer:data,bubbles:true,cancelable:true}))
    }`)
    await app.waitFor("document.querySelectorAll('.composer-attachment').length===2", 'second attachment')
    expired = await app.eval<string>(
      `JSON.parse(localStorage.getItem('hermes.desktop.draft.v1:local/default/${id}')).files.find(f=>f.name==='expired.txt').id`,
    )
    expect(expired).toBeTruthy()
    expect(app.page.logs.filter(line => line.startsWith('uncaught:'))).toEqual([])
    if (!app.process) throw new Error('Missing Electron process')
    const exited = once(app.process, 'exit')
    await app.eval("window.hermes.send('app.quit')")
    expect((await exited)[0]).toBe(0)
  })
  renameSync(join(w.home, 'attachments', expired, 'expired.txt'), join(w.dir, 'withdrawn.txt'))
  execFileSync(HERMES, ['sessions', 'delete', id, '--yes'], {
    env: { ...process.env, HERMES_HOME: w.home },
    cwd: w.home,
    timeout: 60_000,
  })
  const next = await w.launch()
  const notice = '[data-slot=composer-restored-draft]'
  await guard(w, next, 'vanished-draft', async () => {
    await next.waitFor(
      `!!document.querySelector('${notice}') && ${content}==='Unsent note' && ${file}`,
      'restore missing session into fresh draft',
      7000,
    )
    expect(await next.eval(saved + '.session')).toBeUndefined()
    await next.screenshot(join(w.dir, 'vanished-draft.png'))
    await next.click(notice + ' button')
    await next.waitFor(
      `${content}==='' && !document.querySelector('.composer-attachment')`,
      'undo restores the original key',
    )
    await next.eval(`location.hash='#/${id}'`)
    await next.waitFor(
      `!!document.querySelector('${notice}') && ${content}==='Unsent note' && ${file}`,
      'original message recovered again',
    )
    await next.eval(`document.querySelector('${box}').focus()`)
    const end = { key: 'End', code: 'End', windowsVirtualKeyCode: 35 }
    await next.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...end })
    await next.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...end })
    await next.type(' edited')
    await next.click(notice + ' button')
    expect(await next.eval(content)).toBe('Unsent note edited')
    expect(await next.eval(file)).toBe(true)
    expect(w.requests()).toHaveLength(1)
    expect(next.page.logs.filter(line => line.startsWith('uncaught:'))).toEqual([])
    if (!next.process) throw new Error('Missing Electron process')
    const exited = once(next.process, 'exit')
    await next.eval("window.hermes.send('app.quit')")
    expect((await exited)[0]).toBe(0)
  })
  const again = await w.launch()
  await guard(w, again, 'recovered-fresh-restart', async () => {
    await again.waitFor(`${content}==='Unsent note edited' && ${file}`, 'restored draft survives restart')
    await again.click('.composer-attachment-tile[aria-label*="expired.txt"]')
    await again.waitFor(
      "!!document.querySelector('.composer-attachment-preview [role=alert]')",
      'withdrawn upload cannot be previewed',
    )
    await again.press('Escape')
    await again.click('.composer-attachment-remove[aria-label*="expired.txt"]')
    await again.waitFor(
      `${content}==='Unsent note edited' && ${file} && document.querySelectorAll('.composer-attachment').length===1`,
      'only the withdrawn file removed',
    )
    expect(w.requests()).toHaveLength(1)
    await again.eval(`document.querySelector('${box}').focus()`)
    await again.press('Enter')
    await again.waitFor(
      "document.body.innerText.includes('A new conversation.')",
      'explicit send to new conversation',
    )
    const fresh = await again.eval(saved + '.session')
    expect(fresh).toBeTruthy()
    expect(fresh).not.toBe(id)
    expect(again.page.logs.filter(line => line.startsWith('uncaught:'))).toEqual([])
  })
}, 120000)
