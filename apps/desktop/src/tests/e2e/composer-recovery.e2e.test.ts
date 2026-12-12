/** Stop the first request after Enter, before it reaches the live profile gateway.
 * Restart Electron with the same storage and let the user explicitly retry. */
import { expect, test } from 'bun:test'
import { once } from 'node:events'
import { guard, sendPrompt } from './conversation.e2e.test'
import { World } from './world'

const journal = `Object.keys(localStorage).filter(key => key.startsWith('hermes.desktop.send.v1:'))`
const track = (hold: boolean) => `(() => {
  const send = WebSocket.prototype.send
  WebSocket.prototype.send = function(raw) {
    const frame = JSON.parse(raw)
    if (frame.method === 'turn.send') {
      window.observedRequest = frame.params
      if (${hold}) return
    }
    return send.call(this, raw)
  }
})()`

test('portal: interrupted first send survives restart, retries the same request only on click', async () => {
  const world = await World.create([{ text: 'Recovery complete.' }])
  try {
    const app = await world.launch()
    let route = ''
    let request = ''
    const first = 'A prompt before shutdown'
    const later = 'A newer draft'
    await guard(world, app, 'interrupted', async () => {
      await app.eval(track(true))
      await sendPrompt(app, first)
      request = await app.waitFor<string>('JSON.stringify(window.observedRequest)', 'the first wire request')
      route = await app.waitFor<string>('/^#\\/\\d{8}_/.test(location.hash) && location.hash', 'chat route')
      expect(await app.eval(`${journal}.length`)).toBe(1)
      await app.waitFor(
        "document.querySelector('[data-composer-input]')?.innerText.trim() === ''",
        'empty draft',
      )
      await app.eval("document.querySelector('[data-composer-input]').focus()")
      await app.type(later)
      await app.waitFor(
        `document.querySelector('[data-composer-input]').innerText.includes('${later}')`,
        'new draft',
      )
      if (!app.process) throw new Error('Missing Electron process')
      const exited = once(app.process, 'exit')
      await app.eval("window.hermes.send('app.quit')")
      expect((await exited)[0]).toBe(0)
    })
    const next = await world.launch()
    await guard(world, next, 'recovered', async () => {
      await next.eval(track(false))
      await next.eval('location.hash = ' + JSON.stringify(route))
      const row = '[data-slot=interrupted-send]'
      await next.waitFor(
        `document.querySelector('${row}')?.innerText.includes('${first}')`,
        'recovery controls',
      )
      const streams = () => world.requests().filter(entry => entry.body['stream'] === true)
      expect(streams()).toHaveLength(0)
      await next.screenshot(world.dir + '/interrupted-send.png')
      await next.click(row + ' button')
      await next.waitFor("document.body.innerText.includes('Recovery complete.')", 'the retried answer')
      expect(await next.eval('JSON.stringify(window.observedRequest)')).toBe(request)
      expect(streams()).toHaveLength(1)
      expect(await next.eval(`${journal}.length`)).toBe(0)
      expect(await next.eval("document.querySelector('[data-composer-input]').innerText")).toContain(later)
    })
  } finally {
    world.close()
  }
}, 120_000)
