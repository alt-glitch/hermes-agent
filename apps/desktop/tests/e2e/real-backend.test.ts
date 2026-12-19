/**
 * The app against the real backend, not the stand-in: a fresh Hermes home, the worktree's
 * `hermes` (`gateway attach --start`), the fake model, and a WebSocket the page actually opens.
 * This is the test that would have caught the app parsing a `token` that `gateway ensure` never
 * prints: every stand-in test passed while a real local connect failed.
 *
 * Runs on the tree's Electron, and on the packaged Linux build when one is present (`PACKAGED` in
 * harness.ts: an AppImage, the installed deb, or `just desktop package --linux --dir`).
 */

import { afterAll, expect, test } from 'bun:test'
import { spawn } from 'node:child_process'
import { join } from 'node:path'
import { App, freePort, PACKAGED, Page, until } from './harness.ts'
import { available, HERMES, RealBackend, type RoundTrip, wireRoundTrip } from './fixture/real-backend.ts'

const cleanups: (() => void)[] = []
afterAll(() => {
  for (const cleanup of cleanups) cleanup()
})

/** One connect and turn. The first starts the backend (cold under load), longer than one DevTools call may take. */
function roundTrip(page: Page, question: string): Promise<RoundTrip> {
  return page.settle<RoundTrip>(wireRoundTrip(question), 90_000, `the round trip for ${question}`)
}

/** Two connects in a row: each must open its own socket (a ticket opens one handshake). */
async function twoRoundTrips(page: Page): Promise<void> {
  const first = await roundTrip(page, 'first question')
  expect(first).toEqual({ ok: true, protocol: 1, reply: 'first answer' })
  const second = await roundTrip(page, 'second question')
  expect(second).toEqual({ ok: true, protocol: 1, reply: 'second answer' })
}

test.skipIf(!available)(
  'a fresh home connects to the real backend and a turn round-trips over the WebSocket',
  async () => {
    const backend = await RealBackend.create(['first answer', 'second answer'])
    const app = await App.launch({ dir: backend.dir, env: { HERMES_DESKTOP_HERMES: HERMES } })
    cleanups.push(
      () => void app.kill(),
      () => backend.close(),
    )
    const page = await app.firstPage()
    await twoRoundTrips(page)
    expect(backend.serverPid()).not.toBeNull()
    page.close()
  },
  120_000,
)

test.skipIf(!available)(
  "a backend that stops is reported once (main's toast), and Restart Hermes brings it back",
  async () => {
    const backend = await RealBackend.create(['first answer', 'second answer', 'third answer'])
    const app = await App.launch({ dir: backend.dir, env: { HERMES_DESKTOP_HERMES: HERMES } })
    cleanups.push(
      () => void app.kill(),
      () => backend.close(),
    )
    const page = await app.firstPage()
    await twoRoundTrips(page)
    const first = backend.serverPid()
    if (first === null) throw new Error('no server')
    process.kill(first, 'SIGKILL')
    const exited = await until(
      () =>
        page.eval<unknown[] | null>(
          "(r => r.length > 0 ? r : null)(window.received.filter(p => p.channel === 'backend.exited').map(p => p.payload))",
        ),
      30_000,
      'the backend-exited push',
    )
    expect(exited).toEqual([{ profile: 'default', code: null, signal: null }])
    const recycled = await page.settle<{ ok: boolean }>(
      "window.hermes.invoke('backend.recycle', {})",
      90_000,
      'the backend restart',
    )
    expect(recycled.ok).toBe(true)
    expect(backend.serverPid()).not.toBe(first)
    const again = await roundTrip(page, 'third question')
    expect(again).toEqual({ ok: true, protocol: 1, reply: 'third answer' })
    page.close()
  },
  120_000,
)

test.skipIf(!available)(
  'a remote backend is dialed at <base>/api/ws with its token as a subprotocol',
  async () => {
    const backend = await RealBackend.create(['first answer', 'second answer'])
    const { base, token } = backend.ensureServer()
    const app = await App.launch({
      dir: backend.dir,
      env: { HERMES_DESKTOP_REMOTE_URL: base, HERMES_DESKTOP_REMOTE_TOKEN: token },
    })
    cleanups.push(
      () => void app.kill(),
      () => backend.close(),
    )
    const page = await app.firstPage()
    const connection = await page.eval<{ ok: boolean; connection: { wsUrl: string } }>(
      "window.hermes.invoke('backend.connect', {})",
    )
    expect(connection.connection.wsUrl).toBe(`${base.replace('http:', 'ws:')}/api/ws`)
    await twoRoundTrips(page)
    page.close()
  },
  120_000,
)

test.skipIf(!available || PACKAGED === null)(
  'the packaged app connects to the real backend from a fresh home',
  async () => {
    const backend = await RealBackend.create(['first answer', 'second answer'])
    const port = await freePort()
    const child = spawn(PACKAGED ?? '', [`--remote-debugging-port=${port}`], {
      stdio: 'ignore',
      env: {
        ...process.env,
        HERMES_DESKTOP_USER_DATA_DIR: join(backend.dir, 'user-data'),
        HERMES_HOME: backend.home,
        HERMES_DESKTOP_HERMES: HERMES,
        HERMES_DESKTOP_SKIP_QUIT_CONFIRM: '1',
      },
    })
    cleanups.push(
      () => {
        if (child.exitCode === null) child.kill('SIGKILL')
      },
      () => backend.close(),
    )
    const target = await until(
      async () => {
        try {
          const response = await fetch(`http://127.0.0.1:${port}/json/list`, {
            signal: AbortSignal.timeout(1000),
          })
          const list = (await response.json()) as { url: string; webSocketDebuggerUrl: string }[]
          return list.find(t => t.url.endsWith('index.html'))
        } catch {
          return null
        }
      },
      30_000,
      'the packaged window',
    )
    const page = await Page.open(target.webSocketDebuggerUrl, target.url)
    await until(
      () => page.eval<boolean | null>('window.hermes?.boot?.packaged ?? null'),
      10_000,
      'the bridge',
    )
    await twoRoundTrips(page)
    page.close()
  },
  120_000,
)
