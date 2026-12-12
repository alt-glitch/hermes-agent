/** Exercise the focused controls and the answer accepted by the real gateway. */
import { afterEach, expect, test } from 'bun:test'
import { existsSync, mkdtempSync, readFileSync, rmdirSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

import { guard, sendPrompt } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

// The shell short-circuits the second clause. Even a regression cannot delete anything.
const command = 'true || rm -rf build-output/'
const reject = '.approval-actions > button:first-child'
const more = '.approval-more'
const once = '.approval-run'
const menu = '.approval-menu-item'
const focused = (app: AppWindow, selector: string) =>
  app.waitFor(`document.activeElement.matches('${selector}')`, 'focus ' + selector)
const tabTo = async (app: AppWindow, selector: string, shift = false) => {
  await app.press('Tab', shift ? 8 : 0)
  await focused(app, selector)
}

const click = async (app: AppWindow, selector: string) => {
  const point = await app.eval<{ x: number; y: number }>(`(() => {
    const box = document.querySelector('${selector}').getBoundingClientRect()
    return {x: box.x + box.width / 2, y: box.y + box.height / 2}
  })()`)
  const mouse = (type: string) =>
    app.page.call('Input.dispatchMouseEvent', {
      type,
      button: 'left',
      buttons: type === 'mousePressed' ? 1 : 0,
      clickCount: 1,
      ...point,
    })
  await mouse('mouseMoved')
  await mouse('mousePressed')
  await mouse('mouseReleased')
}

const check = (
  name: string,
  decision: 'deny' | 'session' | 'always' | 'once',
  act: (app: AppWindow) => Promise<void>,
) => {
  test(
    'portal: approval ' + name,
    async () => {
      const w = await World.create(
        [{ tool_calls: [{ name: 'terminal', arguments: { command } }] }, { text: 'Decision received.' }],
        { aux: 'Approval' },
      )
      world = w
      const app = await w.launch()
      await guard(w, app, 'approval-' + decision, async () => {
        await sendPrompt(app, 'Review the cleanup command.')
        await app.waitFor('!!document.querySelector(".approval-card")', 'the approval card')
        await app.eval(`(() => {
        const send = WebSocket.prototype.send
        window.decisions = []
        WebSocket.prototype.send = function(raw) {
          const frame = JSON.parse(raw)
          if(frame.method === "turn.respond") window.decisions.push(frame.params.answer.decision)
          return send.call(this,raw)
        }
        document.querySelector(".approval-run").focus()
      })()`)
        await tabTo(app, more, true)
        await tabTo(app, reject, true)
        await act(app)
        await app.waitFor('document.body.innerText.includes("Decision received.")', 'the answer')
        expect(await app.eval('window.decisions')).toEqual([decision])
        const messages = w.requests().findLast(request => request.body['stream'] === true)?.body['messages']
        expect(JSON.stringify(messages)).toContain(
          decision === 'deny' ? 'User denied this command' : 'approved by the user',
        )
        expect(readFileSync(join(w.home, 'config.yaml'), 'utf8').includes('command_allowlist')).toBe(
          decision === 'always',
        )
        await app.waitFor('!document.querySelector(".approval-card")', 'the prompt to leave')
      })
    },
    120_000,
  )
}

check('keyboard Reject never runs the command', 'deny', app => app.press('Enter'))

check('menu closes without granting and Run applies once', 'once', async app => {
  await tabTo(app, more)
  await app.press('Enter')
  await focused(app, menu)
  await app.press('Escape')
  await focused(app, more)
  expect(await app.eval('window.decisions')).toEqual([])
  await tabTo(app, once)
  await app.press('Enter')
})

check('keyboard Always applies the focused item only', 'always', async app => {
  await tabTo(app, more)
  await app.press('Enter')
  await focused(app, menu)
  const down = { key: 'ArrowDown', code: 'ArrowDown', windowsVirtualKeyCode: 40 }
  await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...down })
  await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...down })
  await app.waitFor('document.activeElement.innerText.trim() === "Always allow"', 'focus Always')
  expect(await app.eval('window.decisions')).toEqual([])
  await app.press('Enter')
})

check('pointer session grant never persists', 'session', async app => {
  await click(app, more)
  await app.waitFor('!!document.querySelector(".approval-menu-item")', 'the scope choices')
  await click(app, menu)
})

check('composition or a held key cannot authorize a command', 'deny', async app => {
  await tabTo(app, more)
  await tabTo(app, once)
  await app.eval(`(() => {
    for(const options of [{isComposing:true},{keyCode:229},{repeat:true}]){
      document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true,...options}))
    }
  })()`)
  expect(await app.eval('window.decisions')).toEqual([])
  await click(app, reject)
})

test('portal: approval for a protected file only offers the two allowed choices', async () => {
  const folder = mkdtempSync(join(tmpdir(), 'portal-approval-'))
  const target = join(folder, 'AGENTS.md')
  const w = await World.create(
    [
      { tool_calls: [{ name: 'write_file', arguments: { path: target, content: 'Synthetic test' } }] },
      { text: 'File unchanged.' },
    ],
    { aux: 'Protected file' },
  )
  world = w
  const app = await w.launch()
  await guard(w, app, 'approval-single', async () => {
    await sendPrompt(app, 'Review this file change.')
    await app.waitFor('!!document.querySelector(".approval-card")', 'a single-use approval card')
    expect(await app.eval('document.querySelectorAll(".approval-actions > button").length')).toBe(2)
    expect(await app.eval('!!document.querySelector(".approval-more")')).toBe(false)
    await app.eval('document.querySelector(".approval-run").focus()')
    await tabTo(app, reject, true)
    await app.press('Enter')
    await app.waitFor('document.body.innerText.includes("File unchanged.")', 'file refusal')
    expect(existsSync(target)).toBe(false)
    rmdirSync(folder)
  })
}, 120_000)

test('portal: Enter on an empty composer leaves a pending approval for explicit choice or Stop', async () => {
  const w = await World.create(
    [{ tool_calls: [{ name: 'terminal', arguments: { command } }] }, { text: 'Unused reply.' }],
    { aux: 'Pending approval' },
  )
  world = w
  const app = await w.launch()
  await guard(w, app, 'approval-outside', async () => {
    await sendPrompt(app, 'Decide later')
    await app.waitFor('!!document.querySelector(".approval-card")', 'approval question')
    await app.eval(`(() => {
      const send = WebSocket.prototype.send
      window.commands = []
      WebSocket.prototype.send = function(raw){
        const frame = JSON.parse(raw)
        if (frame.method?.startsWith('turn.')) window.commands.push(frame.method)
        return send.call(this, raw)
      }
      document.querySelector('[data-composer-input]').focus()
    })()`)
    await app.press('Enter')
    expect(await app.eval('window.commands')).toEqual([])
    expect(await app.eval('!!document.querySelector(".approval-card")')).toBe(true)
    await app.click('[aria-label="Stop"]')
    await app.waitFor('!document.querySelector(".approval-card")', 'explicit Stop')
    expect(await app.eval('window.commands')).toEqual(['turn.interrupt'])
  })
}, 120_000)
