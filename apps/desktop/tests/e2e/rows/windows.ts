import { expect } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { Page, pressKeys, until } from '../harness.ts'
import type { App, Driver } from '../harness.ts'
import type { Rows } from '../rows.ts'

/** Every page of the app showing window `kind`, newest last; pages are opened once and kept. */
const opened = new Map<string, Page>()
export async function pagesOf(app: App, kind: string): Promise<Page[]> {
  const found: Page[] = []
  for (const target of await app.targets()) {
    let page = opened.get(target.id)
    if (page === undefined) {
      try {
        page = await Page.open(target.webSocketDebuggerUrl, target.url)
        await until(
          async () =>
            (await page?.eval<boolean>('typeof window.hermes === "object" && Array.isArray(window.received)'))
              ? true
              : null,
          10_000,
          'the bridge',
        )
      } catch {
        continue
      }
      opened.set(target.id, page)
    }
    try {
      if ((await page.eval<string>('window.hermes.boot.window.kind')) === kind) found.push(page)
    } catch {
      // The window closed while we looked.
    }
  }
  return found
}

export const pageOf = (app: App, kind: string, ms = 15_000): Promise<Page> =>
  until(async () => (await pagesOf(app, kind)).at(-1), ms, `a ${kind} window`)

export const gone = (app: App, kind: string, ms = 10_000): Promise<true> =>
  until(
    async () => ((await pagesOf(app, kind)).length === 0 ? true : null),
    ms,
    `the ${kind} window to close`,
  )

export const received = (page: Page, channel: string): Promise<unknown[]> =>
  page.eval<unknown[]>(
    `window.received.filter(r => r.channel === ${JSON.stringify(channel)}).map(r => r.payload)`,
  )

export const visible = (page: Page): Promise<boolean> =>
  page.eval<boolean>('document.visibilityState === "visible"')

/**
 * Whether the page's window is mapped on the X display. Overlays keep running when hidden
 * (`backgroundThrottling: false`), and that also keeps their page "visible", so ask X instead:
 * the top-level window at the page's place and size.
 */
export async function mapped(page: Pick<Page, 'eval'>): Promise<boolean> {
  const [x, y, width, height] = await page.eval<number[]>(
    '[window.screenX, window.screenY, window.outerWidth, window.outerHeight]',
  )
  const tree = spawnSync('xwininfo', ['-root', '-children'], { encoding: 'utf8' }).stdout
  const ids = tree
    .split('\n')
    .filter(line => line.includes(` ${width}x${height}+${x}+${y} `))
    .map(line => line.trim().split(' ')[0] ?? '')
  return ids.some(id =>
    spawnSync('xwininfo', ['-id', id], { encoding: 'utf8' }).stdout.includes('Map State: IsViewable'),
  )
}

/**
 * Round trips on the shared app. The HUD, quick entry, pet and wake cue each run on their own
 * app in `windows.test.ts`, because they hide the main window or need a global chord.
 */
export const windowRows = (d: () => Driver): Rows => ({
  'window.openBrowser': async () => {
    await d().invoke('window.openBrowser', { tabId: 'tab-7' })
    const browser = await pageOf(d().app, 'browser')
    expect(await browser.eval('window.hermes.boot.window')).toEqual({ kind: 'browser', tabId: 'tab-7' })
    await browser.evalEnding(`window.hermes.send('window.control', { action: 'close' })`)
    await gone(d().app, 'browser')
  },
  'window.browserClosed': async () => {
    await until(
      async () => ((await d().pushes('window.browserClosed')).includes('tab-7') ? true : null),
      5000,
      'the browser-closed push',
    )
  },
  'window.openInstance': async () => {
    await d().invoke('window.openInstance', { profile: 'work' })
    const instance = await pageOf(d().app, 'instance')
    expect(await instance.eval('window.hermes.boot.window')).toEqual({ kind: 'instance', profile: 'work' })
    await instance.evalEnding(`window.hermes.send('window.control', { action: 'close' })`)
    await gone(d().app, 'instance')
  },
  'window.relay': async () => {
    await d().invoke('window.openSession', { sessionId: 'relay-target' })
    const session = await until(
      async () => {
        for (const page of await pagesOf(d().app, 'session')) {
          if (
            (await page.eval<{ sessionId: string }>('window.hermes.boot.window')).sessionId === 'relay-target'
          ) {
            return page
          }
        }
        return null
      },
      10_000,
      'the session window',
    )
    await d().send('window.relay', { payload: '{"hello":1}' })
    await until(
      async () => ((await received(session, 'window.relayed')).length > 0 ? true : null),
      5000,
      'the relayed message',
    )
    expect(await received(session, 'window.relayed')).toEqual([{ from: 'main', payload: '{"hello":1}' }])
    // Never back to the sender.
    expect(await d().pushes('window.relayed')).toEqual([])
    await d().refusedSend('window.relay', { payload: 7 })
  },
  'window.relayed': async () => {
    // Checked in the relay row above.
  },
  'window.publish': async () => {
    await d().send('window.publish', { to: 'quick-entry', state: '{"connected":true}' })
    await d().refusedSend('window.publish', { to: 'main', state: '{}' })
  },
  'window.published': async () => {
    // Replayed to a pet that opens later: windows.test.ts.
  },
  'overlay.move': async () => {
    // The main window is not an overlay: refused. A real drag runs in windows.test.ts.
    await d().refusedSend('overlay.move', { phase: 'start' })
  },
  'overlay.place': async () => {
    expect(await d().refused('overlay.place', { x: 0, y: 0, width: 400, height: 200 })).toContain(
      'Only an overlay',
    )
  },
  'overlay.surface': async () => {
    await d().refusedSend('overlay.surface', { clickThrough: true })
  },
  'hud.open': async () => {
    // windows.test.ts: the HUD hides the main window.
    expect(await d().refused('hud.open', { sessionId: '' })).toContain('sessionId')
  },
  'hud.close': async () => {
    // No HUD open: still answers every window that the HUD is closed.
    await d().send('hud.close')
    await until(
      async () =>
        (await d().pushes('hud.changed')).some(
          s => JSON.stringify(s) === '{"open":false,"sessionId":null}',
        ) || null,
      5000,
      'the HUD state',
    )
  },
  'hud.changed': async () => {
    expect((await d().pushes('hud.changed')).length).toBeGreaterThan(0)
  },
  'hud.session': async () => {
    // From a window that is not the HUD it changes nothing; windows.test.ts reports a real one.
    await d().send('hud.session', { sessionId: 'not-the-hud' })
  },
  'hud.reset': async () => {
    expect(await d().invoke<boolean>('hud.reset')).toBe(false)
  },
  'hud.goto': async () => {
    // windows.test.ts
  },
  'hud.cursor': async () => {
    // Pushed only where the HUD needs a cursor feed (Wayland); the test display is X11.
  },
  'quickEntry.settings': async () => {
    expect(await d().invoke('quickEntry.settings')).toEqual({
      enabled: true,
      shortcut: 'CommandOrControl+Shift+Space',
      registered: true,
      error: null,
    } as never)
  },
  'quickEntry.configure': async () => {
    expect(await d().invoke('quickEntry.configure', { shortcut: 'Shift+Escape' })).toMatchObject({
      error: 'invalid',
      shortcut: 'CommandOrControl+Shift+Space',
    })
  },
  'quickEntry.submit': async () => {
    // Only the quick-entry window submits.
    expect(await d().invoke('quickEntry.submit', { text: 'hi' })).toMatchObject({
      ok: false,
      code: 'forbidden',
    })
  },
  'quickEntry.ack': async () => {
    // An answer nobody waits for is dropped.
    await d().send('quickEntry.ack', { correlationId: 'qe-unknown', ok: true })
  },
  'quickEntry.dismiss': async () => {
    await d().send('quickEntry.dismiss')
  },
  'quickEntry.submitted': async () => {
    // windows.test.ts
  },
  'quickEntry.shown': async () => {
    // windows.test.ts (the chord brings the window back)
  },
  'window.size': async () => {
    // window-size.test.ts; from a window that is not the main one it does nothing.
    await d().send('window.size', { mode: 'normal' })
    await d().refusedSend('window.size', { mode: 'tiny' })
  },
  'window.claimF12': async () => {
    // A real F12 toggles DevTools, until the page claims the key: then main stops it and forwards it.
    const tools = async (): Promise<{ id: string; url: string }[]> => {
      const response = await fetch(`http://127.0.0.1:${d().app.cdpPort}/json/list`)
      const list = (await response.json()) as { id: string; url: string }[]
      return list.filter(target => target.url.startsWith('devtools://'))
    }
    const devtools = async (): Promise<boolean> => (await tools()).length > 0
    const forwarded = async () => (await d().pushes('window.f12')) as { key: string; code: string }[]
    const before = (await forwarded()).length
    await d().send('window.claimF12', { claimed: true })
    // A call answered after the claim: main has applied it (one window's IPC is in order).
    await d().invoke('settings.get')
    // Earlier rows open other windows; the key goes to the focused one, so focus this one first.
    await d().page.call('Page.bringToFront', {})
    await until(
      async () => ((await d().page.eval<boolean>('document.hasFocus()')) ? true : null),
      5000,
      'focus',
    )
    pressKeys('F12')
    await until(
      async () => ((await forwarded()).length > before ? true : null),
      5000,
      'the forwarded F12',
    ).catch(async (error: unknown) => {
      throw new Error(`${String(error)} (DevTools open: ${await devtools()})`)
    })
    expect((await forwarded()).at(-1)).toMatchObject({ key: 'F12', code: 'F12' })
    expect(await devtools()).toBe(false)
    await d().send('window.claimF12', { claimed: false })
    await d().invoke('settings.set', { disableF12: false })
    pressKeys('F12')
    await until(async () => ((await devtools()) ? true : null), 10_000, 'DevTools to open on F12')
    // Closed through its target, so later rows find the app as it was: DevTools may hold the keyboard,
    // and a toggle sent before its page has loaded finds it not open yet and opens it again.
    for (const target of await tools())
      await fetch(`http://127.0.0.1:${d().app.cdpPort}/json/close/${target.id}`)
    await until(async () => ((await devtools()) ? null : true), 10_000, 'DevTools to close')
    // Unclaimed, F12 went to DevTools and was not forwarded.
    expect((await forwarded()).length).toBe(before + 1)
  },
  'window.f12': async () => {
    // The window.claimF12 row: a claimed F12 comes back here.
  },
  'quickEntry.lateResult': async () => {
    // After 15 s: the property test drives the timeout (windows-submit-relay.test.ts).
  },
  'pet.open': async () => {
    // windows.test.ts
    expect(
      await d().refused('pet.open', { bounds: { x: 0, y: 0, width: 0, height: 10 }, screen: true }),
    ).toContain('width')
  },
  'pet.close': async () => {
    await d().send('pet.close')
  },
  'pet.request': async () => {
    // Only the pet asks.
    await d().refusedSend('pet.request', { type: 'pop-in' })
  },
  'pet.requested': async () => {
    // windows.test.ts
  },
  'wake.set': async () => {
    await d().refusedSend('wake.set', { state: 'listening' })
  },
  'wake.state': async () => {
    // windows.test.ts
  },
})
