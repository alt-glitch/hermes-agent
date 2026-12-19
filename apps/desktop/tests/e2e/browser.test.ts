/**
 * The in-app browser on the real app under the test display. The stand-in page creates a
 * `<webview>` on a local HTTP server, asking for everything a hostile or careless page could:
 * Node, its own preload, popups, no web security. The guest still has none of them and only our
 * preload; a guest `window.open` opens no window; a trusted `_blank` link click reaches the
 * system browser (a recording `xdg-open` on PATH) and a scripted one does not; a source or
 * partition outside the rules gets no guest at all; mouse buttons 8 and 9 push back and forward
 * to the window while the app page's own history stays put; a guest captures to a PNG.
 */

import { afterAll, beforeAll, describe, expect, test } from 'bun:test'
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { App, clickButton, Driver, Page, stopStandins, TMP, until } from './harness.ts'

const GUEST_PAGE = `<!doctype html><title>guest</title>
<a id="blank" target="_blank" href="/opened-by-click" style="display:block;width:200px;height:60px">open</a>
<a id="scripted" target="_blank" href="/opened-by-script">scripted</a>
<img id="picture" width="40" height="30" style="display:block"
  src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAYAAABytg0kAAAAFklEQVR4nGP8z8DwnwEJMDKgCwAAWJgD/TjEVqMAAAAASUVORK5CYII=">`

let app: App
let main: Driver
let dir: string
let guestServer: ReturnType<typeof Bun.serve>
let otherOrigin: ReturnType<typeof Bun.serve>
const requested: string[] = []

const guestUrl = (path = '/guest'): string => `http://127.0.0.1:${guestServer.port}${path}`
const opened = (): string[] => {
  const log = join(dir, 'opened.log')
  return existsSync(log) ? readFileSync(log, 'utf8').trim().split('\n') : []
}
const desktopLog = (): string => {
  const path = join(app.home, 'logs', 'desktop.log')
  return existsSync(path) ? readFileSync(path, 'utf8') : ''
}

const refusals = (): number => desktopLog().split('guest refused').length - 1

/** The DevTools targets of every guest the app holds. */
async function guestTargets(): Promise<{ url: string; webSocketDebuggerUrl: string }[]> {
  const response = await fetch(`http://127.0.0.1:${app.cdpPort}/json/list`)
  const list = (await response.json()) as { type: string; url: string; webSocketDebuggerUrl: string }[]
  return list.filter(target => target.type === 'webview')
}

async function pageCount(): Promise<number> {
  const response = await fetch(`http://127.0.0.1:${app.cdpPort}/json/list`)
  return ((await response.json()) as { type: string }[]).filter(target => target.type === 'page').length
}

/**
 * Has the stand-in page create a `<webview>` with `attributes`; resolves with its webContents id
 * once the guest's page is ready, or null if no guest came within `ms`.
 */
function attach(attributes: Record<string, string>, ms = 10_000): Promise<number | null> {
  return main.page.eval<number | null>(`new Promise(resolve => {
    const view = document.createElement('webview')
    for (const [name, value] of Object.entries(${JSON.stringify(attributes)})) view.setAttribute(name, value)
    view.style.cssText = 'display:inline-flex;width:640px;height:300px'
    view.addEventListener('dom-ready', () => resolve(view.getWebContentsId()), { once: true })
    setTimeout(() => resolve(null), ${ms})
    window.views = [...(window.views ?? []), view]
    document.body.appendChild(view)
  })`)
}

async function guestPage(url: string): Promise<Page> {
  const target = await until(async () => (await guestTargets()).find(t => t.url === url), 10_000, url)
  return Page.open(target.webSocketDebuggerUrl, target.url)
}

beforeAll(async () => {
  mkdirSync(TMP, { recursive: true })
  dir = mkdtempSync(join(TMP, 'browser-'))
  guestServer = Bun.serve({
    hostname: '127.0.0.1',
    port: 0,
    fetch: request => {
      requested.push(new URL(request.url).pathname)
      return new Response(GUEST_PAGE, { headers: { 'content-type': 'text/html' } })
    },
  })
  // Another origin, answering without CORS headers: only a page without web security can read it.
  otherOrigin = Bun.serve({ hostname: '127.0.0.1', port: 0, fetch: () => new Response('secret') })
  // The system browser and mail app, recording what they were asked to open.
  const bin = join(dir, 'bin')
  mkdirSync(bin)
  for (const name of ['xdg-open', 'xdg-email']) {
    writeFileSync(join(bin, name), `#!/bin/sh\necho "$1" >> '${join(dir, 'opened.log')}'\n`)
    chmodSync(join(bin, name), 0o755)
  }
  // A preload of the page's own choosing; it would expose `window.evil` if it ever ran.
  writeFileSync(join(dir, 'evil.cjs'), "require('electron').contextBridge.exposeInMainWorld('evil', true)\n")
  app = await App.launch({ env: { PATH: `${bin}:${process.env['PATH'] ?? ''}` } })
  main = new Driver(app, await app.firstPage())
  // The bridge is up before the stand-in page has finished parsing; the guests go in its body.
  await until(() => main.page.eval<boolean>("document.readyState === 'complete' || null"), 10_000, 'the page')
})

afterAll(async () => {
  await app.kill()
  stopStandins(app.dir)
  void guestServer.stop(true)
  void otherOrigin.stop(true)
})

describe('the in-app browser', () => {
  let guestId: number
  let guest: Page

  test('a page asking for Node, its own preload, popups and no web security gets none of them', async () => {
    const id = await attach({
      partition: 'persist:hermes-preview',
      src: guestUrl(),
      nodeintegration: '',
      nodeintegrationinsubframes: '',
      preload: `file://${join(dir, 'evil.cjs')}`,
      allowpopups: '',
      disablewebsecurity: '',
      webpreferences: 'nodeIntegration=yes,contextIsolation=no,sandbox=no,webSecurity=no',
    })
    expect(id).toBeNumber()
    guestId = id ?? 0
    guest = await guestPage(guestUrl())
    expect(
      await guest.eval(
        '({ require: typeof require, process: typeof process, evil: typeof window.evil, hermes: typeof window.hermes })',
      ),
    ).toEqual({ require: 'undefined', process: 'undefined', evil: 'undefined', hermes: 'undefined' })
    expect(
      await guest.eval(
        `fetch('http://127.0.0.1:${otherOrigin.port}/').then(r => r.text()).then(() => 'read', () => 'blocked')`,
      ),
    ).toBe('blocked')
  })

  test('a guest window.open opens no window, here or in the system browser', async () => {
    const pages = await pageCount()
    expect(await guest.eval(`String(window.open(${JSON.stringify(guestUrl('/popup'))}))`)).toBe('null')
    await Bun.sleep(1000)
    expect(await pageCount()).toBe(pages)
    expect(requested).not.toContain('/popup')
    expect(opened().filter(url => url.includes('/popup'))).toEqual([])
  })

  test('a trusted click on a target=_blank link opens the system browser; a scripted one does not', async () => {
    await guest.eval("document.getElementById('scripted').click()")
    const [x, y] = await guest.eval<[number, number]>(
      "(r => [r.x + r.width / 2, r.y + r.height / 2])(document.getElementById('blank').getBoundingClientRect())",
    )
    for (const type of ['mousePressed', 'mouseReleased']) {
      // oxlint-disable-next-line no-await-in-loop -- a press, then its release
      await guest.call('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1 })
    }
    await until(() => (opened().length > 0 ? true : null), 5000, 'the system browser')
    expect(opened()).toEqual([guestUrl('/opened-by-click')])
    expect(await guest.eval('location.pathname')).toBe('/guest')
  })

  test("the app page's own window.open opens nothing, not even the system browser (main 77ca6a6d12)", async () => {
    const before = opened().length
    expect(await main.page.eval(`String(window.open(${JSON.stringify(guestUrl('/from-app'))}))`)).toBe('null')
    await Bun.sleep(1000)
    expect(opened().slice(before)).toEqual([])
  })

  test('a source or partition outside the rules gets no guest', async () => {
    const before = (await guestTargets()).length
    const asks: [Record<string, string>, string][] = [
      [{ partition: 'persist:hermes-preview', src: 'data:text/html,<p>hi</p>' }, 'source data:'],
      [{ partition: 'persist:hermes-preview', src: 'chrome://gpu' }, 'source chrome:'],
      [{ partition: 'persist:not-ours', src: guestUrl('/foreign') }, 'partition foreign'],
      [{ src: guestUrl('/no-partition') }, 'partition'],
    ]
    for (const [attributes, reason] of asks) {
      const seen = refusals()
      // oxlint-disable-next-line no-await-in-loop -- one ask at a time, to tie each refusal to it
      expect(await attach(attributes, 1500)).toBeNull()
      // The log is written in batches.
      await until(() => (refusals() > seen ? true : null), 5000, `refusal of ${reason}`)
      expect(refusals()).toBe(seen + 1)
      expect(desktopLog()).toContain(reason)
    }
    expect((await guestTargets()).length).toBe(before)
    expect(requested).not.toContain('/foreign')
    expect(requested).not.toContain('/no-partition')
  })

  test("mouse buttons 8 and 9 push back and forward, and the app page's history stays put", async () => {
    await main.page.eval("history.pushState({}, '', '#one'); history.pushState({}, '', '#two')")
    const before = await main.page.eval<[string, number]>('[location.href, history.length]')
    const [left, top, , height] = await main.page.eval<[number, number, number, number]>(
      '[window.screenX, window.screenY, window.outerWidth, window.outerHeight]',
    )
    // The app's own page, below the guests; a click there takes the keyboard back from the guest.
    const point = [left + 20, top + height - 20] as const
    await main.page.eval(
      "for (const view of window.views.slice(1)) view.remove(); window.views[0].style.cssText = 'position:fixed;left:0;top:0;width:320px;height:200px'",
    )
    clickButton(1, ...point)
    const navigations = async (count: number): Promise<unknown[]> =>
      until(
        async () => {
          const seen = await main.pushes('browser.navigate')
          return seen.length >= count ? seen : null
        },
        5000,
        `${count} browser.navigate`,
      )
    clickButton(8, ...point)
    expect((await navigations(1))[0]).toEqual({ direction: 'back', guest: null })
    clickButton(9, ...point)
    expect((await navigations(2))[1]).toEqual({ direction: 'forward', guest: null })
    expect(await main.page.eval('[location.href, history.length]')).toEqual(before)

    // With the keyboard and the pointer in the guest, the push names it, and the guest walks
    // nowhere by itself: the page decides which pane goes back.
    await guest.eval("location.assign('/guest?second')")
    const second = await guestPage(guestUrl('/guest?second'))
    const inGuest = [left + 260, top + 150] as const
    clickButton(1, ...inGuest)
    clickButton(8, ...inGuest)
    expect((await navigations(3))[2]).toEqual({ direction: 'back', guest: guestId })
    await Bun.sleep(500)
    expect(await second.eval('location.search')).toBe('?second')
    expect(await main.page.eval('[location.href, history.length]')).toEqual(before)
  })

  test("Copy image from a guest's right-click menu copies the picture under the pointer", async () => {
    // A real right click on the guest's picture: main records where the guest's menu opened.
    const point = await guest.eval<{ x: number; y: number }>(
      `(() => { const r = document.getElementById('picture').getBoundingClientRect(); return { x: r.x + 10, y: r.y + 10 } })()`,
    )
    for (const type of ['mouseMoved', 'mousePressed', 'mouseReleased'])
      await guest.call('Input.dispatchMouseEvent', {
        type,
        button: 'right',
        buttons: type === 'mousePressed' ? 2 : 0,
        clickCount: 1,
        ...point,
      })
    await main.invoke('clipboard.writeText', { text: 'before' })
    await main.send('browser.guestEdit', { guest: guestId, action: 'copyImage' })
    const png = await until(
      async () => (await main.invoke<Record<string, number> | null>('clipboard.readImage')) ?? null,
      10_000,
      'the picture on the clipboard',
    )
    expect(Object.keys(png).length).toBeGreaterThan(8)
    // Another window's guest, or no guest at all, is refused.
    await main.refusedSend('browser.guestEdit', { guest: 2 ** 31 - 1, action: 'copyImage' })
  })

  test('a guest captures to a PNG, whole or cut to a rect', async () => {
    const whole = await main.invoke<string>('browser.capture', { guest: guestId })
    expect(whole).toStartWith('data:image/png;base64,')
    const cut = await main.invoke<string>('browser.capture', {
      guest: guestId,
      rect: { x: 0, y: 0, width: 10, height: 20 },
    })
    const png = Buffer.from(cut.slice('data:image/png;base64,'.length), 'base64')
    // The width and height in the PNG header; the test display has a scale of 1.
    expect([png.readUInt32BE(16), png.readUInt32BE(20)]).toEqual([10, 20])
  })
})
