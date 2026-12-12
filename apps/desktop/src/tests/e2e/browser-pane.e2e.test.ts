/** Real Electron guests. Both the renderer and the test page use only local
 * test servers. The popped out window receives no URL in its launch route. */
import { afterEach, expect, test } from 'bun:test'
import { pressKeys } from '../../../tests/e2e/harness'
import { guard } from './conversation.e2e.test'
import { AppWindow, Page, until, World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const pane = '.preview-browser:not([hidden]) '
const address = pane + 'input[aria-label="Address"]'
const guest = pane + 'webview'
const visit = async (window: AppWindow, url: string) => {
  await window.waitFor(`!!document.querySelector('${address}')`, 'address bar visible')
  await window.eval(`{const input=document.querySelector('${address}');input.focus();input.select()}`)
  await window.type(url)
  await window.press('Enter')
}
const title = (name: string) => `document.querySelector('${guest}')?.getTitle()===${JSON.stringify(name)}`
const waitTitle = async (window: AppWindow, name: string) => {
  await window.waitFor(
    `!!document.querySelector('.preview-browser:not([hidden]) button[aria-label="Open preview DevTools"]:enabled') && ${title(name)}`,
    'page ' + name,
  )
}

test(`portal: embedded browser pane keeps a local guest, captures it and returns from a pop-out`, async () => {
  const w = await World.create([])
  world = w
  const server = Bun.serve({
    hostname: '127.0.0.1',
    port: 0,
    fetch(request) {
      const name = new URL(request.url).pathname === '/next' ? 'Second' : 'First'
      return new Response(
        `<!doctype html><title>${name}</title><h1>${name}</h1><script>console.log("preview ${name}")</script>`,
        { headers: { 'content-type': 'text/html' } },
      )
    },
  })
  const url = 'http://127.0.0.1:' + server.port
  try {
    const app = await w.launch()
    await guard(w, app, 'browser-portal', async () => {
      const toggle = async () => {
        const key = { key: 'L', code: 'KeyL', modifiers: 10, windowsVirtualKeyCode: 76 }
        await app.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...key })
        await app.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...key })
      }
      await app.waitFor("!!document.querySelector('[data-composer-input]')", 'chat ready')
      await toggle()
      await visit(app, 'data:text/plain,not-a-page')
      await app.waitFor(
        "!!document.querySelector('.preview-problem') && !document.querySelector('webview')",
        'rejected invalid scheme',
      )
      await visit(app, url + '/first')
      await waitTitle(app, 'First')
      expect(await app.eval(`document.querySelector('${guest}').getAttribute('partition')`)).toBe(
        'persist:hermes-preview',
      )
      await app.click(pane + 'button[aria-label="Show preview console"]')
      await app.waitFor(
        "document.querySelector('.preview-console')?.textContent.includes('preview First')",
        'page log',
      )
      await visit(app, url + '/next')
      await waitTitle(app, 'Second')
      await app.click(pane + 'button[aria-label="Back"]')
      await waitTitle(app, 'First')
      await app.click(pane + 'button[aria-label="Forward"]')
      await waitTitle(app, 'Second')
      const id = await app.eval<number>(`document.querySelector('${guest}').getWebContentsId()`)
      await toggle()
      await app.waitFor("!document.querySelector('.browser-panel')", 'closed browser')
      await toggle()
      await waitTitle(app, 'Second')
      expect(await app.eval(`document.querySelector('${guest}').getWebContentsId()`)).toBe(id)
      await app.click('button[aria-label="Hide right sidebar"]')
      await app.waitFor("!document.querySelector('.browser-panel')", 'temporarily hidden')
      await app.click('button[aria-label="Show right sidebar"]')
      await waitTitle(app, 'Second')
      expect(await app.eval(`document.querySelector('${guest}').getWebContentsId()`)).toBe(id)
      await app.eval(`document.querySelector('${guest}').executeJavaScript('document.title="Before reload"')`)
      await waitTitle(app, 'Before reload')
      await app.eval(`document.querySelector('${guest}').focus()`)
      pressKeys('Control_L', 'r')
      await waitTitle(app, 'Second')
      expect(await app.eval(`document.querySelector('${guest}').getWebContentsId()`)).toBe(id)
      await app.eval(`(() => {
        const send = WebSocket.prototype.send
        window.captures = []
        WebSocket.prototype.send = function(raw) {
          const frame = JSON.parse(raw)
          if (frame.method === 'attachments.put') {
            window.captures.push(frame.params.data)
            if (window.captures.length === 1) {
              frame.params.data = null
              window.rejectCapture = () => send.call(this, JSON.stringify(frame))
              return
            }
          }
          return send.call(this, raw)
        }
      })()`)
      const capture = pane + 'button[aria-label="Screen capture"]'
      await app.eval(`{
        document.querySelector('${capture}').click()
        document.querySelector('${guest}').dispatchEvent(new Event('did-navigate'))
      }`)
      await app.waitFor(
        '!!document.querySelector(".composer-upload [role=alert]")',
        'late capture discarded',
        5000,
      )
      expect(await app.eval("document.querySelectorAll('.composer-upload button').length")).toBe(1)
      expect(await app.eval('window.captures.length')).toBe(0)
      await app.click('.composer-upload button')
      await app.click(capture)
      await app.waitFor('!!window.rejectCapture', 'capture in flight')
      await app.waitFor(
        "document.querySelector('.composer-upload [role=status]')?.textContent.includes('preview.png')",
        'pending capture holds the draft',
        5000,
      )
      await app.eval('window.rejectCapture()')
      await app.waitFor('!!document.querySelector(".composer-upload [role=alert]")', 'capture refused')
      await app.eval(
        `document.querySelector('${guest}').executeJavaScript('document.body.style.background="red"')`,
      )
      await app.click('.composer-upload button:first-child')
      await app.waitFor(
        "document.querySelector('.composer-attachment')?.textContent.includes('preview.png')",
        'staged capture',
      )
      expect(
        await app.eval('window.captures.length === 2 && window.captures[0] === window.captures[1]'),
      ).toBe(true)
      const existing = new Set((await AppWindow.targets(app.port)).map(item => item.webSocketDebuggerUrl))
      await app.click(pane + 'button[aria-label="Pop out"]')
      const out = await until(
        async () =>
          (await AppWindow.targets(app.port)).find(
            item => item.type === 'page' && !existing.has(item.webSocketDebuggerUrl),
          ),
        15000,
        'browser window',
      )
      expect(out.url).not.toContain(url)
      const popup = new AppWindow(await Page.open(out.webSocketDebuggerUrl, out.url), app.port)
      try {
        await waitTitle(popup, 'Second')
        await visit(popup, url + '/first')
        await waitTitle(popup, 'First')
        // Pop in destroys its own debugger target. Reply to Runtime.evaluate
        // before the click, then verify the effect from the surviving window.
        expect(
          await popup.eval(`(() => {
            const button = document.querySelector('${pane}button[aria-label="Pop in"]:enabled')
            if (!button) return false
            setTimeout(() => button.click(), 0)
            return true
          })()`),
        ).toBe(true)
        await waitTitle(app, 'First')
        await until(
          async () =>
            (await AppWindow.targets(app.port)).some(
              item => item.webSocketDebuggerUrl === out.webSocketDebuggerUrl,
            )
              ? undefined
              : true,
          15000,
          'the pop-out window closes',
        )
        await app.eval(`document.querySelector('${address}').focus()`)
        pressKeys('Control_L', 'w')
        await app.waitFor("!document.querySelector('.browser-panel')", 'native close focuses browser only')
        expect(await app.text('.composer-attachment')).toContain('preview.png')
      } finally {
        popup.page.close()
      }
    })
  } finally {
    void server.stop(true)
  }
}, 120000)
