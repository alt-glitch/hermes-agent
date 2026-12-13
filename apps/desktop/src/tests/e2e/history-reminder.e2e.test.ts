/** The real window with scripted disk estimates. The dispatcher and storage
 * side of the same decision run in test_rpc_advice.py against SQLite. */

import { afterEach, expect, test } from 'bun:test'
import { join } from 'node:path'
import { guard } from './conversation.e2e.test'
import { World, until } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const installReplies = `(() => {
  const send = WebSocket.prototype.send
  window.decisions = []
  let offers = 0
  console.info('history signal ready')
  WebSocket.prototype.send = function (raw) {
    const request = JSON.parse(raw)
    if (request.method === 'bots.activity') {
      const observe = event => {
        const message = JSON.parse(event.data)
        if (message.id === request.id && message.result) {
          this.removeEventListener('message', observe)
          window.activityReady = true
        }
      }
      this.addEventListener('message', observe)
    }
    const reply = data => this.dispatchEvent(new MessageEvent('message', {
      data: JSON.stringify({jsonrpc:'2.0', id:request.id, ...data})
    }))
    if (request.method === 'sessions.prune_advice') {
      offers++
      queueMicrotask(() => reply({result:{
        offer:'sample-' + offers,
        lines:['Low disk space: 1 GB free of 100 GB.',
               'Delete ended sessions older than 90 days, including archived sessions.',
               'Pruning would remove about 2 GB of history.',
               '/autoprune on to enable, /autoprune off to keep everything.']
      }}))
      return
    }
    if (request.method === 'sessions.prune_decide') {
      window.decisions.push(request.params)
      window.finishReminder = ok => reply(ok ? {result:{ok:true}} :
        {error:{code:-32000,message:'This low-disk reminder is no longer current.',data:{kind:'conflict'}}})
      return
    }
    return send.call(this, raw)
  }
})()`

for (const action of ['on', 'off', 'later', 'stale', 'reconnect', 'delivery']) {
  test(`portal: history reminder needs an explicit decision (${action})`, async () => {
    const w = await World.create(action === 'delivery' ? [{ text: 'A parcel arrived.' }] : [])
    world = w
    const app = await w.launch()
    await guard(w, app, 'history-reminder-' + action, async () => {
      await app.waitFor("!!document.querySelector('[data-composer-input]')", 'initial composer')
      if (action === 'delivery')
        await app.eval("localStorage.setItem('hermes.plugin.hermes-bots.activity-toasts','true')")
      await app.page.call('Page.enable', {})
      await app.page.call('Page.addScriptToEvaluateOnNewDocument', { source: installReplies })
      await app.page.call('Page.reload', {})
      await until(
        () => (app.page.logs.some(line => line.includes('history signal ready')) ? true : null),
        10_000,
        'new document',
      )
      const trigger =
        "[...document.querySelectorAll('.toast-action')].find(x=>x.innerText==='Review options')"
      await app.waitFor(`!!(${trigger})`, 'low disk warning', 10_000)
      if (action === 'delivery') {
        await app.waitFor('window.activityReady === true', 'first activity snapshot')
        w.seed('Delivery status')
        await app.waitFor(
          "document.querySelector('.toast-title')?.innerText==='Hermes has new activity'",
          'newer alert',
        )
        await app.click('.toast-action')
        await app.waitFor(
          `document.body.innerText.includes('A parcel arrived.') && !!(${trigger})`,
          'chat and earlier warning',
        )
        expect(await app.eval('window.decisions')).toEqual([])
      }
      expect(await app.eval("!!document.querySelector('[role=dialog]')")).toBe(false)
      await app.eval(`(${trigger}).click()`)
      const modal = "document.querySelector('[role=dialog]')"
      await app.waitFor(`${modal}?.innerText.includes('including archived sessions')`, 'retention window')
      expect(await app.eval(`${modal}.innerText`)).toContain('2 GB of history')
      expect(await app.eval('window.decisions')).toEqual([])
      if (action === 'reconnect') {
        await app.press('Escape')
        await app.waitFor(`!${modal} && !(${trigger})`, 'dismissed without a decision')
        await app.eval("document.querySelector('.portal-machine-status').focus()")
        await app.press('Enter')
        await app.waitFor("!!document.querySelector('.backend-menu')", 'gateway actions')
        await app.click('.backend-menu-tool[aria-label="Reconnect machine"]')
        await app.waitFor(`!!(${trigger})`, 'new offer after reconnect', 10_000)
        await app.eval(`(${trigger}).click()`)
        await app.waitFor(`!!${modal}`, 'fresh review')
        expect(await app.eval('window.decisions')).toEqual([])
      }
      if (action === 'later') await app.screenshot(join(w.dir, 'history-review.png'))
      const pick =
        action === 'stale' ? 'on' : action === 'reconnect' || action === 'delivery' ? 'off' : action
      const button = `[data-retention="${pick}"]`
      await app.click(button)
      await app.waitFor('window.decisions.length === 1', 'one request')
      expect(await app.eval(`document.querySelector('${button}').disabled`)).toBe(true)
      expect(await app.eval('window.decisions')).toEqual([
        { offer: action === 'reconnect' ? 'sample-2' : 'sample-1', action: pick },
      ])
      await app.eval(`window.finishReminder(${action !== 'stale'})`)
      if (action === 'stale') {
        await app.waitFor(
          `${modal}?.querySelector('[role=alert]')?.textContent.includes('/autoprune')`,
          'a failed decision stays visible',
        )
        await app.press('Escape')
      }
      await app.waitFor(`!${modal}`, 'review closed')
      expect(await app.eval('window.decisions.length')).toBe(1)
    })
  }, 90_000)
}
