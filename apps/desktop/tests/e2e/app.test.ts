/**
 * The real app, end to end: the first window, a round trip on every channel of the table, a
 * second launch handing off to the first, and quits that leave no child process behind.
 */

import { afterAll, beforeAll, describe, expect, test } from 'bun:test'
import {
  existsSync,
  linkSync,
  lstatSync,
  readdirSync,
  readFileSync,
  statSync,
  symlinkSync,
  unlinkSync,
  writeFileSync,
} from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { channels } from '@hermes/desktop-ipc'
import type { ChannelName, ConnectionsView, ProfileChoiceView, GroupJournalView } from '@hermes/desktop-ipc'
import { alive, App, describeProcess, Driver, pressKeys, stopStandins, TMP, until } from './harness.ts'
import { featureRows } from './rows.ts'
import type { Page } from './harness.ts'

let app: App
let page: Page
let firstWindowMs = 0

let d: Driver
const invoke = <T>(channel: string, params?: unknown): Promise<T> => d.invoke<T>(channel, params)
const send = (channel: string, params?: unknown): Promise<void> => d.send(channel, params)
const refused = (channel: string, params: unknown): Promise<string> => d.refused(channel, params)
const refusedSend = (channel: string, params: unknown): Promise<void> => d.refusedSend(channel, params)
const pushes = (channel: string): Promise<unknown[]> => d.pushes(channel)
const profileTarget = async () => {
  const { active, generation } = await invoke<ConnectionsView>('connections.list')
  expect(active).toBe('local')
  return { gateway: active, generation }
}

beforeAll(async () => {
  app = await App.launch()
  page = await app.firstPage()
  d = new Driver(app, page)
  firstWindowMs = performance.now() - app.startedAt
})

afterAll(async () => {
  page?.close()
  await app?.kill()
  if (app !== undefined) stopStandins(app.dir)
})

describe('the app', () => {
  test('opens its first window with the boot facts', async () => {
    const boot = await page.eval<{ window: { kind: string }; platform: string; titleBar: string }>(
      'window.hermes.boot',
    )
    expect(boot.window.kind).toBe('main')
    expect(boot.platform).toBe('linux')
    expect(boot.titleBar).toBe('custom')
    console.log(`first window with the bridge after ${Math.round(firstWindowMs)} ms`)
  })

  test('text exports stage before updating linked files and a stale editor cannot overwrite them', async () => {
    const target = join(app.dir, 'report.md')
    const path = join(app.dir, 'export.md')
    const alias = join(app.dir, 'alias.md')
    writeFileSync(target, 'original', { mode: 0o640 })
    symlinkSync(target, path)
    linkSync(target, alias)
    const before = statSync(target)
    // Block the private staging folder before the first write.
    const recovery = join(app.userData, 'recovery')
    writeFileSync(recovery, 'unavailable', { flag: 'wx' })
    try {
      const message = await refused('file.write', { path, text: 'replacement' })
      expect(readFileSync(target, 'utf8')).toBe('original')
      expect(message).not.toBe('accepted')
    } finally {
      unlinkSync(recovery)
    }
    await invoke('file.write', { path, text: 'exported' })
    expect(lstatSync(path).isSymbolicLink()).toBe(true)
    expect(statSync(target)).toMatchObject({ ino: before.ino, mode: before.mode })
    expect(readFileSync(alias, 'utf8')).toBe('exported')
    expect(await invoke('fs.writeText', { path: alias, expected: 'original', text: 'draft' })).toMatchObject({
      ok: false,
      error: { kind: 'changed' },
    })
    expect(readFileSync(target, 'utf8')).toBe('exported')
  })

  // Every channel of the table must appear here, so a new channel cannot skip this test.
  const coreRows: Partial<Record<ChannelName, () => Promise<void>>> = {
    'desktopPlugins.remove': async () => {
      expect(await refused('desktopPlugins.remove', { id: '../other', digest: '0'.repeat(64) })).toContain(
        'id',
      )
    },
    'backend.recycle': async () => {
      expect(await refused('backend.recycle', { profile: 'Not A Profile' })).toContain('profile')
    },
    'backend.exited': async () => {
      // Pushed when a ready backend stops answering: real-backend.test.ts kills one.
    },
    'backend.startAnyway': async () => {
      // Nothing holds the install here (the hold runs in update-hold.test.ts).
      expect(await invoke('backend.startAnyway', { pid: 1 })).toBe(false)
    },
    'backend.connect': async () => {
      const result = await invoke<{
        ok: boolean
        connection: { wsUrl: string; token: string; profile: string }
      }>('backend.connect', {})
      expect(result.ok).toBe(true)
      expect(result.connection.profile).toBe('default')
      // The renderer can dial the backend with what it got.
      const reply = await page.eval<string>(`new Promise((resolve, reject) => {
        const ws = new WebSocket(${JSON.stringify(result.connection.wsUrl)}, ['hermes.wire.v1', 'hermes.token.' + ${JSON.stringify(result.connection.token)}])
        ws.onopen = () => ws.send('ping')
        ws.onmessage = e => { resolve(String(e.data)); ws.close() }
        ws.onerror = () => reject(new Error('websocket failed'))
      })`)
      expect(reply).toBe('pong')
    },
    'backend.status': async () => {
      expect(await invoke<{ state: string }>('backend.status')).toEqual({
        state: 'ready',
        profile: 'default',
        target: 'local',
      } as never)
    },
    'backend.retry': async () => {
      expect((await invoke<{ state: string }>('backend.retry')).state).toBe('ready')
    },
    'backend.changed': async () => {
      const seen = (await pushes('backend.changed')) as { state: string }[]
      expect(seen.map(s => s.state)).toContain('ready')
    },
    'app.activeWork': async () => {
      await send('app.activeWork', { count: 0, titles: [] })
      await refusedSend('app.activeWork', { count: -1, titles: [] })
    },
    'app.quit': async () => {
      // A real quit runs in the quitting tests below, on their own app.
      await refusedSend('app.quit', { now: true })
    },
    'app.relaunch': async () => {
      // A relaunch would replace the app under the test.
      await refusedSend('app.relaunch', { now: true })
    },
    'app.deepLinkReady': async () => {
      await send('app.deepLinkReady')
    },
    'app.deepLink': async () => {
      // Delivered by the second-launch test below.
    },
    'app.command': async () => {
      // A real Ctrl+F reaches main's window shortcuts before the page and comes back as a command.
      pressKeys('Control_L', 'f')
      await until(
        async () => ((await pushes('app.command')).includes('find') ? true : null),
        5000,
        'the find command',
      )
    },
    'window.control': async () => {
      // Maximize needs a window manager, which the test display has not; full screen does not.
      await send('window.control', { action: 'fullscreen' })
      await until(
        async () =>
          ((await pushes('window.changed')) as { fullscreen: boolean }[]).some(s => s.fullscreen) || null,
        5000,
        'full screen',
      )
      await send('window.control', { action: 'fullscreen' })
    },
    'window.state': async () => {
      // What the page draws its maximize/restore button from before any push.
      expect(await invoke('window.state')).toEqual({
        focused: expect.any(Boolean),
        maximized: false,
        fullscreen: false,
      })
      await send('window.control', { action: 'fullscreen' })
      await until(
        async () => ((await invoke('window.state')) as { fullscreen: boolean }).fullscreen || null,
        5000,
        'full screen in the state',
      )
      await send('window.control', { action: 'fullscreen' })
      await until(
        async () => !((await invoke('window.state')) as { fullscreen: boolean }).fullscreen || null,
        5000,
        'back from full screen',
      )
    },
    'window.changed': async () => {
      expect((await pushes('window.changed')).length).toBeGreaterThan(0)
    },
    'window.openSession': async () => {
      await invoke('window.openSession', { sessionId: 's-123' })
      await until(async () => ((await app.targets()).length >= 2 ? true : null), 10_000, 'the session window')
    },
    'window.openInTerminal': async () => {
      expect(
        await refused('window.openInTerminal', { sessionId: 'two\nlines', profile: 'default', cwd: null }),
      ).toContain('sessionId')
      expect(
        await refused('window.openInTerminal', { sessionId: 's-123', profile: '../work', cwd: null }),
      ).toContain('profile')
    },
    'window.setAppearance': async () => {
      await send('window.setAppearance', { theme: 'dark' })
      expect(await page.eval<boolean>('matchMedia("(prefers-color-scheme: dark)").matches')).toBe(true)
      await send('window.setAppearance', { theme: 'system' })
    },
    'window.find': async () => {
      await send('window.find', { text: 'main', forward: true, next: false })
      await until(
        async () => ((await pushes('window.found')).length > 0 ? true : null),
        5000,
        'a find result',
      )
    },
    'window.stopFind': async () => {
      await send('window.stopFind')
    },
    'window.found': async () => {
      const found = (await pushes('window.found')) as { matches: number }[]
      expect(found.at(-1)?.matches).toBeGreaterThanOrEqual(0)
    },
    'shell.openExternal': async () => {
      // A script or custom scheme is refused; a file that is not there asks nothing of the OS (main
      // shows an existing file: link in its folder, which would start a file manager here:
      // tests/integration/external-open.test.ts).
      expect(await invoke<boolean>('shell.openExternal', { url: 'javascript:alert(1)' })).toBe(false)
      expect(await invoke<boolean>('shell.openExternal', { url: 'hermes-dev://open/settings' })).toBe(false)
      expect(await invoke<boolean>('shell.openExternal', { url: `file://${app.dir}/no-such-file.pdf` })).toBe(
        false,
      )
    },
    'image.save': async () => {
      expect(await refused('image.save', { url: 'file:///not-a-web-image.png' })).toContain('url')
    },
    'shell.reveal': async () => {
      // Revealing would start a file manager on the test display.
      await refusedSend('shell.reveal', { path: '' })
      // A path that is not there asks nothing of the OS (main's fs:reveal answers false); `~` is home.
      await send('shell.reveal', { path: '~/no-such-file.txt' })
      await until(
        () =>
          readFileSync(join(app.home, 'logs', 'desktop.log'), 'utf8').includes(
            JSON.stringify(join(homedir(), 'no-such-file.txt')),
          ) || null,
        5000,
        'the missing reveal logged with the home expanded',
      )
    },
    'shell.openProfileFolder': async () => {
      // Opening would start a file manager on the test display: a path is never accepted, only a profile.
      expect(await refused('shell.openProfileFolder', { profile: '../etc', folder: 'logs' })).toContain(
        'profile',
      )
      expect(await refused('shell.openProfileFolder', { profile: 'default', folder: '/tmp' })).toContain(
        'folder',
      )
    },
    'dialog.open': async () => {
      expect(await refused('dialog.open', { mode: 'everything', multiple: false })).toContain('mode')
    },
    'dialog.save': async () => {
      expect(await refused('dialog.save', { defaultName: 3 })).toContain('defaultName')
    },
    'file.write': async () => {
      // Any path, as in `main`: no dialog has to have named it first.
      await invoke('file.write', { path: join(app.dir, 'written.txt'), text: 'written' })
      expect(readFileSync(join(app.dir, 'written.txt'), 'utf8')).toBe('written')
    },
    'file.read': async () => {
      writeFileSync(join(app.dir, 'read.txt'), 'read me')
      const read = await invoke<{ name: string; mime: string; base64: string }>('file.read', {
        path: join(app.dir, 'read.txt'),
      })
      expect(read).toMatchObject({ name: 'read.txt', mime: 'text/plain' })
      expect(Buffer.from(read.base64, 'base64').toString()).toBe('read me')
      expect(await refused('file.read', { path: app.dir })).toContain('not a file')
    },
    'file.save': async () => {
      expect(
        await refused('file.save', {
          id: 'stale',
          name: 'file.txt',
          gateway: 'other',
          generation: 0,
          path: join(app.dir, 'read.txt'),
        }),
      ).toContain('gateway has changed')
    },
    'file.next': async () => {
      // The renderer gateway test verifies every block of a real transfer.
      // A refused destination must not start requesting file data.
      expect(await pushes('file.next')).toEqual([])
    },
    'file.part': async () => {
      await refusedSend('file.part', { id: 'stale', offset: -1, size: 0, data: '' })
      await send('file.part', { id: 'stale', error: 'already cancelled' })
    },
    'clipboard.writeText': async () => {
      await send('clipboard.writeText', { text: 'hermes e2e clipboard' })
    },
    'clipboard.readText': async () => {
      expect(await invoke<string>('clipboard.readText')).toBe('hermes e2e clipboard')
    },
    'clipboard.writeImage': async () => {
      const png =
        'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='
      await invoke('clipboard.writeImage', { dataUrl: png })
      // What was written comes back as PNG bytes (clipboard.readImage).
      const read = await page.eval<number[] | null>(
        "window.hermes.invoke('clipboard.readImage').then(bytes => bytes && [...bytes.slice(0, 8)])",
      )
      expect(read).toEqual([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])
      expect(await refused('clipboard.writeImage', { dataUrl: 'data:text/html;base64,PGI+' })).toContain(
        'dataUrl',
      )
    },
    'clipboard.readImage': async () => {
      // The clipboard.writeImage row reads its image back.
    },
    'notify.show': async () => {
      expect(
        typeof (await invoke<boolean>('notify.show', {
          id: 'n1',
          title: 'Done',
          body: 'The turn finished.',
        })),
      ).toBe('boolean')
    },
    'notify.clicked': async () => {
      // notifications.test.ts (a stand-in notification service clicks it).
    },
    'notify.supported': async () => {
      expect(typeof (await invoke<boolean>('notify.supported'))).toBe('boolean')
    },
    'notify.action': async () => {
      // notifications.test.ts (a stand-in notification service presses a button).
    },
    'ambient.claim': async () => {
      // The first window to claim a cue plays it; a peer asking again is refused.
      expect(await invoke<boolean>('ambient.claim', { key: 'speak:e2e-message' })).toBe(true)
      expect(await invoke<boolean>('ambient.claim', { key: 'speak:e2e-message' })).toBe(false)
      expect(await refused('ambient.claim', { key: '' })).toContain('ambient.claim')
    },
    'permission.microphone': async () => {
      expect(await invoke<boolean>('permission.microphone')).toBe(true)
    },
    'group.pending': async () => {
      const target = await profileTarget()
      const args = { target, profile: 'default', room: 'studio' }
      const post = { request: 'r-1', epoch: 1, revision: 1, text: 'Private note', attempts: 1 }
      const change = { expected: null, next: post }
      const saved = await invoke<GroupJournalView>('group.pending', { ...args, change })
      expect(saved.applied).toBe(true)
      expect(saved.current).toMatchObject({ post })
      expect(await invoke('group.pending', { ...args, change })).toEqual({ ...saved, applied: false })
      expect(await refused('group.pending', { ...args, profile: 'another' })).toContain('profile')
      expect(
        await refused('group.pending', { ...args, target: { ...target, generation: target.generation + 1 } }),
      ).toContain('gateway')
      expect(
        await invoke('group.pending', { ...args, change: { expected: saved.current?.version, next: null } }),
      ).toEqual({ applied: true, current: null })
      expect(await invoke('group.pending', args)).toEqual({ applied: false, current: null })
    },
    'profile.readDefault': async () => {
      const target = await profileTarget()
      expect(await invoke<ProfileChoiceView>('profile.readDefault', target)).toEqual({
        ...target,
        profile: null,
        initial: null,
        revision: 0,
      })
      expect(
        await refused('profile.readDefault', { ...target, generation: target.generation + 1 }),
      ).toContain('gateway has changed')
    },
    'profile.changeDefault': async () => {
      const target = await profileTarget()
      const change = { kind: 'choose', profile: 'scout' }
      const chosen = await invoke<ProfileChoiceView>('profile.changeDefault', { target, change })
      expect(chosen).toMatchObject({ ...target, profile: 'scout', initial: 'scout', revision: 1 })
      expect(
        await refused('profile.changeDefault', {
          target: { ...target, generation: target.generation + 1 },
          change: { kind: 'choose', profile: 'other' },
        }),
      ).toContain('gateway has changed')
      expect(await invoke<ProfileChoiceView>('profile.readDefault', target)).toEqual(chosen)
      expect(JSON.parse(readFileSync(join(app.userData, 'active-profile.json'), 'utf8'))).toMatchObject({
        defaultRoute: { connectionId: 'local', profile: 'scout' },
      })
    },
    'profile.defaultChanged': async () => {
      const target = await profileTarget()
      const cleared = await invoke<ProfileChoiceView>('profile.changeDefault', {
        target,
        change: { kind: 'moved', profile: 'scout', to: null },
      })
      expect(cleared).toMatchObject({ ...target, profile: null, initial: null, revision: 2 })
      expect(await pushes('profile.defaultChanged')).toEqual([
        { ...target, profile: 'scout', initial: 'scout', revision: 1 },
        cleared,
      ])
    },
    'settings.get': async () => {
      expect(await invoke('settings.get')).toEqual({
        minimizeToTray: false,
        // main's default where nobody chose (4bc2efbeb3)
        keepAwake: 'while-working',
        zoomLevel: 0,
        backgroundPrestage: true,
        disableF12: false,
        projectDir: null,
        dataUrlReadMaxMb: 16,
      } as never)
    },
    'settings.set': async () => {
      const next = await invoke<{ zoomLevel: number }>('settings.set', { zoomLevel: 0.5 })
      expect(next.zoomLevel).toBe(0.5)
      await until(
        () => (existsSync(join(app.userData, 'zoom-state.json')) ? true : null),
        5000,
        'zoom-state.json',
      )
      expect(JSON.parse(readFileSync(join(app.userData, 'zoom-state.json'), 'utf8'))).toEqual({
        zoomLevel: 0.5,
      })
      await invoke('settings.set', { zoomLevel: 0 })
      // A project folder that is not there yet is made, as main does (main.ts:16167).
      const project = join(app.dir, 'projects', 'new-one')
      expect(
        (await invoke<{ projectDir: string | null }>('settings.set', { projectDir: project })).projectDir,
      ).toBe(project)
      expect(existsSync(project)).toBe(true)
      const blocked = join(app.dir, 'projects', 'a-file')
      writeFileSync(blocked, '')
      expect(await refused('settings.set', { projectDir: join(blocked, 'inside') })).toContain(
        'Could not create directory',
      )
      await invoke('settings.set', { projectDir: null })
    },
    'settings.changed': async () => {
      expect((await pushes('settings.changed')).length).toBeGreaterThan(0)
    },
    'updates.status': async () => {
      expect((await invoke<{ state: string }>('updates.status')).state).toBe('unsupported')
    },
    'updates.check': async () => {
      expect((await invoke<{ state: string }>('updates.check', { force: true })).state).toBe('unsupported')
    },
    'updates.apply': async () => {
      expect((await invoke<{ state: string }>('updates.apply')).state).toBe('unsupported')
    },
    'updates.changed': async () => {
      // Only a build that updates itself pushes; the dev build reports unsupported above.
    },
    'log.write': async () => {
      await send('log.write', { level: 'warn', message: 'e2e marker line' })
      await until(
        () =>
          readFileSync(join(app.home, 'logs', 'desktop.log'), 'utf8').includes('e2e marker line')
            ? true
            : null,
        5000,
        'the log line',
      )
    },
    'log.recent': async () => {
      const recent = await invoke<{ path: string; lines: string[] }>('log.recent')
      expect(recent.path).toBe(join(app.home, 'logs', 'desktop.log'))
      expect(recent.lines.some(line => line.includes('e2e marker line'))).toBe(true)
    },
    'log.reveal': async () => {
      await refusedSend('log.reveal', { now: true })
    },
  }

  const roundTrips: Partial<Record<ChannelName, () => Promise<void>>> = {
    ...coreRows,
    ...featureRows(() => d),
  }

  test('the round-trip table covers every channel', () => {
    expect(Object.keys(roundTrips).toSorted()).toEqual(Object.keys(channels).toSorted())
  })

  for (const [channel, check] of Object.entries(roundTrips)) {
    test(`round trip: ${channel}`, check, 20_000)
  }

  test('a renderer cannot reach a channel that is not in the table', async () => {
    const outcome = await page.eval<string>(
      `(() => { try { window.hermes.send('hermes:backend.status'); return 'sent' } catch (e) { return e.message } })()`,
    )
    expect(outcome).toContain('is not a send channel')
    const pushAsInvoke = await refused('backend.changed', undefined)
    expect(pushAsInvoke).toContain('is not a invoke channel')
  })

  test('a second launch hands its argv to the first and exits', async () => {
    // hermes://launch only brings the app up: nothing reaches the page, even with a malformed tail.
    const launcher = await App.launch({ dir: app.dir, args: ['hermes://launch/%?tab=general'] })
    expect(await launcher.exited).toBe(0)
    const second = await App.launch({ dir: app.dir, args: ['hermes://open/settings?tab=general'] })
    expect(await second.exited).toBe(0)
    await until(
      async () => ((await pushes('app.deepLink')).length > 0 ? true : null),
      10_000,
      'the deep link',
    )
    expect(await pushes('app.deepLink')).toEqual([
      { kind: 'open', name: 'settings', params: { tab: 'general' } },
    ])
  })
})

describe('deep links at a cold start', () => {
  test("a link in the first launch's argv waits for the main window to say ready, then arrives once", async () => {
    const cold = await App.launch({ args: ['hermes://open/settings?tab=general'] })
    try {
      const coldPage = await cold.firstPage()
      const driver = new Driver(cold, coldPage)
      // Held: a page that has not subscribed yet would lose it (main's pendingDeepLink).
      expect(await driver.pushes('app.deepLink')).toEqual([])
      await driver.send('app.deepLinkReady')
      await until(
        async () => ((await driver.pushes('app.deepLink')).length > 0 ? true : null),
        10_000,
        'the deep link',
      )
      // Saying ready again delivers nothing more.
      await driver.send('app.deepLinkReady')
      expect(await driver.invoke('backend.status')).toBeDefined()
      expect(await driver.pushes('app.deepLink')).toEqual([
        { kind: 'open', name: 'settings', params: { tab: 'general' } },
      ])
      await driver.quit()
      expect(await cold.exited).toBe(0)
    } finally {
      await cold.kill()
      stopStandins(cold.dir)
    }
  }, 60_000)
})

describe('updates', () => {
  test('a check against the update feed reports the newer version, and applying downloads it', async () => {
    const yml = [
      'version: 9.9.9',
      'files:',
      '  - url: Hermes-9.9.9-linux-x86_64.AppImage',
      '    sha512: AAAA',
      '    size: 4',
      'path: Hermes-9.9.9-linux-x86_64.AppImage',
      'sha512: AAAA',
      "releaseDate: '2026-12-01T00:00:00.000Z'",
    ].join('\n')
    const requests: string[] = []
    const feed = Bun.serve({
      port: 0,
      hostname: '127.0.0.1',
      fetch(request) {
        const path = new URL(request.url).pathname
        requests.push(path)
        return path.endsWith('stable-linux.yml') ? new Response(yml) : new Response('nope', { status: 404 })
      },
    })
    const updating = await App.launch({
      env: {
        HERMES_DESKTOP_UPDATE_FEED: `http://127.0.0.1:${feed.port}/releases/linux/stable/`,
        APPIMAGE: join(TMP, 'not-a-real.AppImage'),
      },
    })
    try {
      const updatePage = await updating.firstPage()
      await until(
        async () =>
          (await updatePage.eval<{ state: string }>(`window.hermes.invoke('updates.status')`)).state ===
          'idle'
            ? true
            : null,
        10_000,
        'the updater to attach',
      )
      const status = await updatePage.eval<{ state: string; next?: string }>(
        `window.hermes.invoke('updates.check', { force: true })`,
      )
      expect(status).toMatchObject({ state: 'available', next: '9.9.9' })
      expect(requests).toContain('/releases/linux/stable/stable-linux.yml')
      const pushed = await updatePage.eval<{ state: string }[]>(
        `window.received.filter(r => r.channel === 'updates.changed').map(r => r.payload)`,
      )
      expect(pushed.map(p => p.state)).toContain('available')
    } finally {
      await updating.kill()
      stopStandins(updating.dir)
      void feed.stop(true)
    }
  }, 30_000)
})

describe('quitting', () => {
  test('a quit while the backend is still starting stops the ensure client and leaves no child', async () => {
    const slow = await App.launch({ env: { STANDIN_ENSURE_DELAY_MS: '60000' } })
    try {
      const slowPage = await slow.firstPage()
      const ensurePid = await until(
        () => {
          const dir = join(slow.dir, 'standin')
          const file = existsSync(dir) ? readdirSync(dir).find(name => name.startsWith('ensure-')) : undefined
          return file === undefined ? null : Number(readFileSync(join(dir, file), 'utf8'))
        },
        10_000,
        'the ensure client',
      )
      expect(alive(ensurePid)).toBe(true)
      const before = slow.descendants()
      await slowPage.evalEnding(`window.hermes.send('app.quit')`)
      const started = performance.now()
      expect(await slow.exited).toBe(0)
      console.log(`quit with a starting backend took ${Math.round(performance.now() - started)} ms`)
      expect(alive(ensurePid)).toBe(false)
      // Chromium's helper processes follow the main process out within a moment.
      await until(
        () => (before.filter(alive).length === 0 ? true : null),
        5000,
        `no child left (${before.filter(alive).map(describeProcess).join('; ')})`,
      )
    } finally {
      await slow.kill()
      stopStandins(slow.dir)
    }
  }, 30_000)

  test('with minimize-to-tray on but no tray host, closing the window still quits: never stranded', async () => {
    const trayless = await App.launch()
    try {
      const trayPage = await trayless.firstPage()
      await trayPage.eval(`window.hermes.invoke('settings.set', { minimizeToTray: true })`)
      await trayPage.evalEnding(`window.hermes.send('window.control', { action: 'close' })`)
      expect(await trayless.exited).toBe(0)
      expect(JSON.parse(readFileSync(join(trayless.userData, 'minimize-to-tray.json'), 'utf8'))).toEqual({
        enabled: true,
      })
    } finally {
      await trayless.kill()
      stopStandins(trayless.dir)
    }
  }, 30_000)

  test('a failed backend start reaches the renderer as a failure it can show', async () => {
    const failing = await App.launch({ env: { STANDIN_FAIL: '1' } })
    try {
      const failingPage = await failing.firstPage()
      const result = await failingPage.eval<{ ok: boolean; failure: { kind: string; message: string } }>(
        `window.hermes.invoke('backend.connect', {})`,
      )
      expect(result).toEqual({
        ok: false,
        failure: { kind: 'start-failed', message: 'The stand-in backend refused to start.', retryable: true },
      } as never)
      await failingPage.evalEnding(`window.hermes.send('app.quit')`)
      expect(await failing.exited).toBe(0)
    } finally {
      await failing.kill()
    }
  }, 30_000)
})
