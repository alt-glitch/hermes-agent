import { afterEach, expect, test } from 'bun:test'
import { once } from 'node:events'
import { guard, sendPrompt } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const handle = '.aui-md-table th:first-child [data-md-col-handle]'
const boundaries = async (app: AppWindow) => {
  const box = await app.eval<{ x: number; y: number; width: number; height: number }>(
    `document.querySelector('${handle}').getBoundingClientRect().toJSON()`,
  )
  return (type: string, delta: number, clickCount = 1) =>
    app.page.call('Input.dispatchMouseEvent', {
      type,
      button: 'left',
      buttons: type === 'mouseReleased' ? 0 : 1,
      clickCount,
      x: box.x + box.width / 2 + delta,
      y: box.y + box.height / 2,
    })
}
const sizes = (app: AppWindow) =>
  app.eval<readonly [number, number, number]>(
    "[...document.querySelectorAll('.aui-md-table th')].map(th=>th.getBoundingClientRect().width)",
  )

test('portal: Markdown table columns resize by drag, restore after restart and reset by double-click', async () => {
  const text = '|Task|Progress|Owner|\n|---|---|---|\n|Catalog|Finished|Rhea|\n|Review|Ongoing|Noah|'
  const w = await World.create([{ text }], { aux: 'Planning' })
  world = w
  const app = await w.launch()
  let route = ''
  let resized = 0
  await guard(w, app, 'columns', async () => {
    await sendPrompt(app, 'portal', 'Show the team plan')
    await app.waitFor(
      `!!document.querySelector('${handle}') && document.body.innerText.includes('Noah')`,
      'table',
    )
    route = await app.eval<string>('location.hash')
    const original = await sizes(app)
    const move = await boundaries(app)
    await move('mousePressed', 0)
    await move('mouseMoved', 45)
    await move('mouseReleased', 45)
    await app.waitFor("document.querySelectorAll('.aui-md-table col').length===3", 'fixed table')
    const current = await sizes(app)
    expect(current[0] - original[0]).toBeCloseTo(45, 0)
    expect(original[1] - current[1]).toBeCloseTo(45, 0)
    expect(current[2]).toBeCloseTo(original[2], 0)
    resized = current[0]
    if (!app.process) throw new Error('Missing Electron process')
    const exited = once(app.process, 'exit')
    await app.eval("window.hermes.send('app.quit')")
    expect((await exited)[0]).toBe(0)
  })
  const next = await w.launch()
  await guard(w, next, 'columns-restart', async () => {
    await next.eval('location.hash=' + JSON.stringify(route))
    await next.waitFor("document.querySelectorAll('.aui-md-table col').length===3", 'restored columns')
    expect((await sizes(next))[0]).toBeCloseTo(resized, 0)
    await next.eval(`document.querySelector('${handle}').focus()`)
    const key = { key: 'ArrowRight', code: 'ArrowRight', windowsVirtualKeyCode: 39 }
    await next.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...key })
    await next.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...key })
    expect((await sizes(next))[0]).toBeCloseTo(resized + 12, 0)
    const click = await boundaries(next)
    await click('mousePressed', 0)
    await click('mouseReleased', 0)
    await click('mousePressed', 0, 2)
    await click('mouseReleased', 0, 2)
    await next.waitFor("!document.querySelector('.aui-md-table col')", 'automatic layout')
    expect(await next.eval("localStorage.getItem('hermes.desktop.mdTableColumns.v1')")).toBeNull()
  })
})
