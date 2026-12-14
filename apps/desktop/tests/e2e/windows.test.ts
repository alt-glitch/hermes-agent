/**
 * The windows beyond the main one, on the real app under the test display: each kind opens with
 * its boot facts and closes; the HUD hands its session back; quick entry answers a real global
 * chord and hands its prompt to the main window; the pet follows the main
 * window's state; the HUD's place and quick entry's chord survive a relaunch; a chord another
 * program holds reads as taken; quitting with every kind open leaves no window and no child.
 */

import { afterEach, describe, expect, test } from 'bun:test'
import { spawn, spawnSync } from 'node:child_process'
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { alive, App, describeProcess, Driver, Page, pressKeys, stopStandins, until } from './harness.ts'
import { gone, mapped, pageOf, pagesOf, received, visible } from './rows/windows.ts'

const apps: App[] = []
const launch = async (dir?: string): Promise<App> => {
  const app = await App.launch(dir === undefined ? {} : { dir })
  apps.push(app)
  return app
}

afterEach(async () => {
  for (const app of apps.splice(0)) {
    await app.kill()
    stopStandins(app.dir)
  }
})

/** Real X input through XTEST: a pointer move, or a key grab another program holds. */
const X11 = `
import ctypes, sys, time
x11 = ctypes.CDLL("libX11.so.6"); xtst = ctypes.CDLL("libXtst.so.6")
x11.XOpenDisplay.restype = ctypes.c_void_p
x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]; x11.XDefaultRootWindow.restype = ctypes.c_ulong
x11.XStringToKeysym.restype = ctypes.c_ulong
x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
x11.XGrabKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_int]
xtst.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
x11.XFlush.argtypes = [ctypes.c_void_p]; x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
d = x11.XOpenDisplay(None)
if sys.argv[1] == "move":
    xtst.XTestFakeMotionEvent(d, -1, int(sys.argv[2]), int(sys.argv[3]), 0); x11.XFlush(d)
else:
    code = x11.XKeysymToKeycode(d, x11.XStringToKeysym(sys.argv[2].encode()))
    # Control|Shift, with and without NumLock (Mod2) and CapsLock (Lock), as a hotkey tool does.
    for extra in (0, 2, 16, 18):
        x11.XGrabKey(d, code, 4 | 1 | extra, x11.XDefaultRootWindow(d), 1, 1, 1)
    x11.XSync(d, 0); print("held", flush=True); time.sleep(60)
`
const movePointer = (x: number, y: number): void => {
  const result = spawnSync('python3', ['-I', '-c', X11, 'move', String(x), String(y)], { encoding: 'utf8' })
  if (result.status !== 0) throw new Error(result.stderr)
}

const bounds = (page: Page): Promise<number[]> =>
  page.eval<number[]>('[window.screenX, window.screenY, window.outerWidth, window.outerHeight]')

const pushed = (page: Page, channel: string, ms = 5000): Promise<unknown[]> =>
  until(
    async () => {
      const seen = await received(page, channel)
      return seen.length > 0 ? seen : null
    },
    ms,
    channel,
  )

describe('the windows beyond the main one', () => {
  test('the HUD opens on a session, hides the app, retargets, moves, and hands its session back on Cmd/Ctrl+W', async () => {
    const app = await launch()
    const main = new Driver(app, await app.firstPage())
    expect(await main.invoke('hud.open', { sessionId: 's-hud' })).toEqual({
      open: true,
      sessionId: 's-hud',
    } as never)
    const hud = await pageOf(app, 'hud')
    expect(await hud.eval('window.hermes.boot.window')).toEqual({
      kind: 'hud',
      sessionId: 's-hud',
      profile: null,
      windowing: { clickThrough: false, drag: 'main', cursorFeed: false },
    })
    await until(
      async () => ((await visible(main.page)) ? null : true),
      10_000,
      'the main window to step aside',
    )
    expect(await main.pushes('hud.changed')).toContainEqual({ open: true, sessionId: 's-hud' })

    // Asked again from the app for another chat: the open HUD switches to it.
    await main.invoke('hud.open', { sessionId: 's-other' })
    expect(await pushed(hud, 'hud.goto')).toEqual(['s-other'])

    // The drag runs in main: the window follows the real pointer from where it was grabbed.
    const [x0 = 0, y0 = 0, w0 = 0, h0 = 0] = await bounds(hud)
    movePointer(x0 + 100, y0 + 50)
    await hud.eval(`window.hermes.send('overlay.move', { phase: 'start' })`)
    movePointer(x0 + 160, y0 + 90)
    await hud.eval(`window.hermes.send('overlay.move', { phase: 'move' })`)
    await until(async () => ((await bounds(hud))[0] === x0 + 60 ? true : null), 5000, 'the HUD to follow')
    expect(await bounds(hud)).toEqual([x0 + 60, y0 + 40, w0, h0])
    await hud.eval(`window.hermes.send('overlay.move', { phase: 'end' })`)

    // A resize below the minimum is held at it.
    expect(
      await hud.eval(`window.hermes.invoke('overlay.place', { x: 50, y: 60, width: 100, height: 100 })`),
    ).toEqual({ x: 50, y: 60, width: 380, height: 160 })
    expect(await hud.eval(`window.hermes.invoke('hud.reset')`)).toBe(true)

    // The HUD moved to another chat by itself; Cmd/Ctrl+W there leaves HUD mode with that chat.
    await hud.eval(`window.hermes.send('hud.session', { sessionId: 's-3' })`)
    pressKeys('Control_L', 'w')
    await gone(app, 'hud')
    await until(async () => ((await visible(main.page)) ? true : null), 5000, 'the main window back')
    expect((await main.pushes('hud.changed')).at(-1)).toEqual({ open: false, sessionId: 's-3' })
    // The close chord went to the HUD, not to the app's tabs.
    expect(await main.pushes('app.command')).not.toContain('close-tab')
  }, 60_000)

  test('another profile respawns the HUD; hud.close from the app closes it', async () => {
    const app = await launch()
    const main = new Driver(app, await app.firstPage())
    await main.invoke('hud.open', {})
    const first = await pageOf(app, 'hud')
    await main.invoke('hud.open', { sessionId: 's-w', profile: 'work' })
    await until(
      async () => {
        const huds = await pagesOf(app, 'hud')
        return huds.length === 1 && huds[0] !== first ? huds[0] : null
      },
      10_000,
      'the respawned HUD',
    )
    const second = await pageOf(app, 'hud')
    expect(await second.eval('window.hermes.boot.window.profile')).toBe('work')
    // The superseded window's close neither brought the app back nor said the HUD closed.
    expect((await main.pushes('hud.changed')).at(-1)).toEqual({
      open: true,
      sessionId: 's-w',
      profile: 'work',
    })
    await main.send('hud.close')
    await gone(app, 'hud')
    expect((await main.pushes('hud.changed')).at(-1)).toEqual({
      open: false,
      sessionId: 's-w',
      profile: 'work',
    })
  }, 60_000)

  test('quick entry: the global chord summons it, the prompt reaches the main window, the chord puts it away', async () => {
    const app = await launch()
    const main = new Driver(app, await app.firstPage())
    await main.send('window.publish', { to: 'quick-entry', state: '{"connected":true}' })
    pressKeys('Control_L', 'Shift_L', 'space')
    const quick = await pageOf(app, 'quick-entry')
    expect(await quick.eval('window.hermes.boot.window')).toEqual({ kind: 'quick-entry' })
    await until(async () => ((await mapped(quick)) ? true : null), 5000, 'quick entry to show')
    // What the main window published before the window existed was replayed when it loaded.
    expect(await pushed(quick, 'window.published')).toEqual(['{"connected":true}'])

    expect(await quick.eval(`window.hermes.invoke('quickEntry.submit', { text: '   ' })`)).toMatchObject({
      ok: false,
      code: 'empty',
    })
    await quick.eval(
      `void (window.pending = window.hermes.invoke('quickEntry.submit', { text: ' remind me at 5 ', target: 'new' }))`,
    )
    const [submitted] = (await pushed(main.page, 'quickEntry.submitted')) as {
      correlationId: string
      target: string
      text: string
    }[]
    expect(submitted).toMatchObject({ target: 'new', text: 'remind me at 5' })
    // Only the main window answers.
    await quick.eval(
      `window.hermes.send('quickEntry.ack', { correlationId: ${JSON.stringify(submitted?.correlationId)}, ok: true })`,
    )
    await main.send('quickEntry.ack', { correlationId: submitted?.correlationId, ok: true })
    expect(await quick.eval('window.pending')).toEqual({ ok: true })
    // A delivered prompt puts quick entry away and brings the app forward.
    await until(async () => ((await mapped(quick)) ? null : true), 5000, 'quick entry to go')

    pressKeys('Control_L', 'Shift_L', 'space')
    await until(async () => ((await mapped(quick)) ? true : null), 5000, 'quick entry again')
    // Brought back by the chord: told so, to start a fresh capture (main's hermes:quick-entry:shown).
    expect(await pushed(quick, 'quickEntry.shown')).toEqual([null])
    pressKeys('Control_L', 'Shift_L', 'space')
    await until(async () => ((await mapped(quick)) ? null : true), 5000, 'the chord to put it away')
    expect(await pagesOf(app, 'quick-entry')).toHaveLength(1)
  }, 60_000)

  test('the pet opens wholly on screen, relays both ways, and pops back in when it closes by itself', async () => {
    const app = await launch()
    const main = new Driver(app, await app.firstPage())
    await main.send('window.publish', { to: 'pet', state: '{"busy":true}' })
    const placed = await main.invoke<{ x: number; y: number; width: number; height: number }>('pet.open', {
      bounds: { x: -100, y: 40, width: 200, height: 220 },
      screen: true,
    })
    // Mostly off the left edge: pulled wholly onto the display it overlaps.
    expect(placed).toEqual({ x: 0, y: 40, width: 200, height: 220 })
    const pet = await pageOf(app, 'pet')
    expect(await pet.eval('window.hermes.boot.window')).toEqual({ kind: 'pet' })
    expect(await pushed(pet, 'window.published')).toEqual(['{"busy":true}'])
    await main.send('window.publish', { to: 'pet', state: '{"busy":false}' })
    await until(
      async () => ((await received(pet, 'window.published')).length === 2 ? true : null),
      5000,
      'state',
    )

    // The pet's saved spot reaches the app clamped on screen.
    await pet.eval(
      `window.hermes.send('pet.request', { type: 'bounds', bounds: { x: 100000, y: 10, width: 200, height: 220 } })`,
    )
    await pet.eval(`window.hermes.send('pet.request', { type: 'submit', text: 'hello' })`)
    const asks = (await until(
      async () => {
        const seen = await main.pushes('pet.requested')
        return seen.length >= 2 ? seen : null
      },
      5000,
      'the pet requests',
    )) as { type: string; text?: string; bounds?: { x: number; width: number } }[]
    expect(asks[0]?.type).toBe('bounds')
    expect((asks[0]?.bounds?.x ?? 0) + (asks[0]?.bounds?.width ?? 0)).toBeLessThanOrEqual(
      await main.page.eval<number>('screen.availWidth'),
    )
    expect(asks[1]).toEqual({ type: 'submit', text: 'hello' })
    expect(
      await pet.eval(`window.hermes.invoke('overlay.place', { x: 10, y: 10, width: 300, height: 300 })`),
    ).toEqual({
      x: 10,
      y: 10,
      width: 300,
      height: 300,
    })

    // Taken back by the app: no pop-in echo.
    await main.send('pet.close')
    await gone(app, 'pet')
    expect((await main.pushes('pet.requested')).some(r => (r as { type: string }).type === 'pop-in')).toBe(
      false,
    )

    // Closed by itself: the app hears pop-in.
    await main.invoke('pet.open', { bounds: { x: 10, y: 10, width: 120, height: 120 }, screen: false })
    const again = await pageOf(app, 'pet')
    // Arm the pet before asking it to close. Its DevTools target can vanish before
    // replying to an evaluation that closes its own window.
    await again.eval(`window.hermes.on('window.published', state => {
      if (state === '{"dismiss":true}') window.hermes.send('window.control', { action: 'close' })
    }); true`)
    await main.send('window.publish', { to: 'pet', state: '{"dismiss":true}' })
    await until(
      async () =>
        (await main.pushes('pet.requested')).some(r => (r as { type: string }).type === 'pop-in')
          ? true
          : null,
      5000,
      'pop-in',
    )
    await gone(app, 'pet')
  }, 60_000)

  test('the wake cue is macOS only (its notch): elsewhere a wake state opens no window', async () => {
    const app = await launch()
    const main = new Driver(app, await app.firstPage())
    await main.send('wake.set', { state: 'detected' })
    await Bun.sleep(1500)
    const kinds = await Promise.all(
      (await app.targets()).map(async target => {
        const page = await Page.open(target.webSocketDebuggerUrl, target.url)
        try {
          return await page.eval<string>('window.hermes.boot.window.kind')
        } finally {
          page.close()
        }
      }),
    )
    expect(kinds).not.toContain('wake')
  }, 60_000)

  test("the HUD's place and quick entry's chord survive a relaunch", async () => {
    const first = await launch()
    const main = new Driver(first, await first.firstPage())
    await main.invoke('hud.open', {})
    const hud = await pageOf(first, 'hud')
    await hud.eval(`window.hermes.invoke('overlay.place', { x: 120, y: 90, width: 700, height: 300 })`)
    expect(await main.invoke('quickEntry.configure', { shortcut: 'ctrl + shift + k' })).toEqual({
      enabled: true,
      shortcut: 'Control+Shift+K',
      registered: true,
      error: null,
    } as never)
    const hudFile = join(first.userData, 'hud-state.json')
    await until(
      () => (existsSync(hudFile) && JSON.parse(readFileSync(hudFile, 'utf8')).width === 700 ? true : null),
      5000,
      'hud-state.json',
    )
    expect(JSON.parse(readFileSync(hudFile, 'utf8'))).toEqual({ x: 120, y: 90, width: 700, height: 300 })
    expect(JSON.parse(readFileSync(join(first.userData, 'quick-entry.json'), 'utf8'))).toEqual({
      enabled: true,
      shortcut: 'Control+Shift+K',
    })
    await main.send('app.quit')
    expect(await first.exited).toBe(0)

    const second = await launch(first.dir)
    const again = new Driver(second, await second.firstPage())
    expect(await again.invoke('quickEntry.settings')).toEqual({
      enabled: true,
      shortcut: 'Control+Shift+K',
      registered: true,
      error: null,
    } as never)
    await again.invoke('hud.open', {})
    expect(await bounds(await pageOf(second, 'hud'))).toEqual([120, 90, 700, 300])
    pressKeys('Control_L', 'Shift_L', 'k')
    await pageOf(second, 'quick-entry')
    expect(await again.invoke('quickEntry.configure', { enabled: false })).toMatchObject({
      registered: false,
    })
    await gone(second, 'quick-entry')
  }, 90_000)

  test('a chord another program holds reads as taken, and the feature keeps its old chord', async () => {
    const holder = spawn('python3', ['-I', '-c', X11, 'grab', 'j'], { stdio: ['ignore', 'pipe', 'inherit'] })
    try {
      await new Promise(resolve => holder.stdout.once('data', resolve))
      const app = await launch()
      const main = new Driver(app, await app.firstPage())
      expect(await main.invoke('quickEntry.configure', { shortcut: 'Control+Shift+J' })).toEqual({
        enabled: true,
        shortcut: 'Control+Shift+J',
        registered: false,
        error: 'taken',
      } as never)
    } finally {
      holder.kill('SIGKILL')
    }
  }, 60_000)

  test('quitting with every kind open leaves no window and no child', async () => {
    const app = await launch()
    const main = new Driver(app, await app.firstPage())
    await main.invoke('window.openSession', { sessionId: 's-1' })
    await main.invoke('window.openInstance', {})
    await main.invoke('window.openBrowser', { tabId: 'b-1' })
    await main.invoke('pet.open', { bounds: { x: 20, y: 20, width: 120, height: 120 }, screen: true })
    pressKeys('Control_L', 'Shift_L', 'space')
    await main.invoke('hud.open', { sessionId: 's-1' })
    // The wake cue is macOS only: not among them here.
    const kinds = ['main', 'session', 'instance', 'browser', 'pet', 'quick-entry', 'hud']
    for (const kind of kinds) await pageOf(app, kind)
    const before = app.descendants()
    await main.send('app.quit')
    expect(await app.exited).toBe(0)
    await until(
      () => (before.filter(alive).length === 0 ? true : null),
      5000,
      `no child left (${before.filter(alive).map(describeProcess).join('; ')})`,
    )
  }, 60_000)
})
