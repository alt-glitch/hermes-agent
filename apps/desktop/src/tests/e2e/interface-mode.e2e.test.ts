import { afterEach, expect, test } from 'bun:test'
import { guard } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const key = async (app: AppWindow, letter: string, shift = false) => {
  const base = {
    key: letter.toLowerCase(),
    code: 'Key' + letter,
    windowsVirtualKeyCode: letter.charCodeAt(0),
    modifiers: shift ? 10 : 2,
  }
  await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...base })
  await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...base })
}

const run = async (app: AppWindow, label: string, toggle = false) => {
  await key(app, 'K')
  const palette = "document.querySelector('[role=dialog] [role=combobox]')"
  await app.waitFor('document.activeElement===' + palette, 'command palette')
  await app.type(label)
  const row =
    "[...document.querySelectorAll('[role=option]')].find(row=>row.textContent.startsWith(" +
    JSON.stringify(label) +
    '))'
  await app.waitFor('!!(' + row + ')', label)
  await app.eval('(' + row + ').click()')
  if (toggle) await app.press('Escape')
  await app.waitFor('!' + palette, 'palette closed')
}

test(`portal: interface mode leaves advanced panes and unsent drafts intact`, async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'mode-portal', async () => {
    const composer = "document.querySelector('[data-composer-input]')"
    const status = "!!document.querySelector('.portal-status-bar[data-expanded=true]')"
    const panel = "!!document.querySelector('.workspace-panel')"
    await app.waitFor('!!' + composer, 'chat ready')
    await app.eval(composer + '.focus()')
    await app.type('A draft before switching')
    await key(app, 'J')
    await app.waitFor(panel + ' && ' + status, 'advanced layout')
    await run(app, 'Switch to Simple mode')
    await app.waitFor('!' + panel + ' && !' + status, 'simple layout')
    await run(app, 'Toggle logs', true)
    await app.waitFor("!!document.querySelector('.workspace-logs .cc-log')", 'temporary logs panel')
    await run(app, 'Switch to Advanced mode')
    await app.waitFor(
      panel + ' && ' + status + " && !document.querySelector('.workspace-logs')",
      'restored advanced layout',
    )
    expect(await app.eval(composer + '.textContent')).toBe('A draft before switching')
    await run(app, 'Toggle agent rail', true)
    await app.waitFor("!!document.querySelector('.portal-rail[data-collapsed=true]')", 'folded rail')
    await run(app, 'Toggle agent rail', true)
    await app.waitFor("!!document.querySelector('.portal-rail[data-collapsed=false]')", 'restored rail')
    await key(app, 'F', true)
    await app.waitFor("document.activeElement?.matches('.portal-chat-search input')", 'sidebar search')
  })
}, 120000)

const width = (app: AppWindow, expected: number) =>
  app.waitFor(
    `document.querySelector('.portal-rail')?.getBoundingClientRect().width === ${expected}`,
    'rail width ' + expected,
  )

test('portal: a migrated rail remembers the last expanded width after folding and restarting', async () => {
  const w = await World.create([])
  world = w
  const handle = "document.querySelector('.portal-nav-resize-handle')"
  const first = await w.launch({ prefs: { 'hermes.desktop.profileRailVisible': 'false' } })
  await guard(w, first, 'rail-resize', async () => {
    await width(first, 80)
    await first.eval(handle + '.focus()')
    await first.press('ArrowRight')
    await width(first, 200)
    await first.press('ArrowRight')
    await width(first, 208)
    const point = await first.eval<{ x: number; y: number }>(
      `(() => {const rect=${handle}.getBoundingClientRect();return {x:rect.x+2,y:rect.y+90}})()`,
    )
    const mouse = async (type: string, dx: number) =>
      first.page.call('Input.dispatchMouseEvent', {
        type,
        x: point.x + dx,
        y: point.y,
        button: 'left',
        buttons: type === 'mouseReleased' ? 0 : 1,
        clickCount: 1,
      })
    await mouse('mousePressed', 0)
    await mouse('mouseMoved', 85)
    await mouse('mouseReleased', 85)
    await width(first, 240)
    await first.click('.portal-nav-wing-badge')
    await width(first, 80)
    await first.screenshot(w.dir + '/rail-folded.png')
  })
  const second = await w.launch()
  await guard(w, second, 'rail-reopen', async () => {
    await width(second, 80)
    await second.click('.portal-nav-wing-badge')
    await width(second, 240)
    await second.screenshot(w.dir + '/rail-reopened.png')
  })
}, 120000)
