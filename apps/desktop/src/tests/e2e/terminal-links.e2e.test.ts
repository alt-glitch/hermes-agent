/** Click real xterm links and let the isolated guest load only loopback pages. */
import { afterEach, expect, test } from 'bun:test'
import { pressKeys } from '../../../tests/e2e/harness'
import { guard } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const activate = async (app: AppWindow, text: string, modified: boolean) => {
  // Xterm underlines OSC 8 labels and renders each underlined space as NBSP.
  const row =
    "[...document.querySelectorAll('.xterm-rows > div')].find(e=>e.textContent.replaceAll('\\u00a0',' ').trim()===" +
    JSON.stringify(text) +
    ')'
  await app.waitFor('!!' + row, 'terminal output ' + text)
  const box = await app.eval<{ left: number; top: number; height: number }>(
    row + '.getBoundingClientRect().toJSON()',
  )
  const point = { x: box.left + 14, y: box.top + box.height / 2, modifiers: modified ? 2 : 0 }
  await app.page.call('Input.dispatchMouseEvent', { type: 'mouseMoved', ...point })
  await app.waitFor("!!document.querySelector('.xterm-cursor-pointer')", 'hover terminal link')
  await app.page.call('Input.dispatchMouseEvent', {
    type: 'mousePressed',
    ...point,
    button: 'left',
    buttons: 1,
    clickCount: 1,
  })
  await app.page.call('Input.dispatchMouseEvent', {
    type: 'mouseReleased',
    ...point,
    button: 'left',
    buttons: 0,
    clickCount: 1,
  })
}
const page = (name: string) =>
  "!!document.querySelector('.preview-browser:not([hidden]) button[aria-label=\"Open preview DevTools\"]:enabled') && document.querySelector('.preview-browser:not([hidden]) webview')?.getTitle()===" +
  JSON.stringify(name)

for (const shell of ['classic', 'portal'] as const) {
  test(
    shell + ': terminal links route text and OSC targets to the local browser only on Ctrl-click',
    async () => {
      const w = await World.create([])
      world = w
      const server = Bun.serve({
        hostname: '127.0.0.1',
        port: 0,
        fetch(request) {
          const title = new URL(request.url).pathname === '/guide' ? 'Guide' : 'Status'
          return new Response('<!doctype html><title>' + title + '</title>', {
            headers: { 'content-type': 'text/html' },
          })
        },
      })
      const origin = 'http://127.0.0.1:' + server.port
      try {
        const app = await w.launch({
          prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
        })
        await guard(w, app, 'terminal-links-' + shell, async () => {
          await app.waitFor(
            "document.hasFocus() && !!document.querySelector('[data-composer-input]')",
            'chat',
          )
          pressKeys('Control_L', 'grave')
          await app.waitFor(
            "document.querySelector('.workspace-xterm[data-terminal-status=live] textarea')===document.activeElement",
            'shell',
          )
          await app.type(
            "printf '\\033]8;;" + origin + '/guide\\aRead guide\\033]8;;\\a\\n' + origin + "/status\\n'",
          )
          await app.press('Enter')
          await activate(app, 'Read guide', false)
          expect(await app.eval("!!document.querySelector('.browser-panel')")).toBe(false)
          await activate(app, 'Read guide', true)
          await app.waitFor(page('Guide'), 'OSC 8 link opened')
          await activate(app, origin + '/status', true)
          await app.waitFor(page('Status'), 'plain URL opened')
        })
      } finally {
        void server.stop(true)
      }
    },
    120000,
  )
}
