/**
 * The packaged Linux build (`just desktop package --stand-in-renderer --linux --dir`), when one is
 * present: it boots, says it is packaged, and keeps the DevTools port closed whatever
 * `HERMES_DESKTOP_CDP_PORT` says (as in `main`). The test gets in the way a packaged smoke test
 * does: Chromium's own `--remote-debugging-port` switch on the command line, which only someone
 * starting the binary by hand can pass.
 */

import { afterAll, expect, test } from 'bun:test'
import { spawn } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { alive, FIXTURE, freePort, Page, stopStandins, TMP, until } from './harness.ts'

const BINARY = join(import.meta.dir, '..', '..', 'release', 'linux-unpacked', 'Hermes')
const present = process.platform === 'linux' && existsSync(BINARY)
let stop = async (): Promise<void> => undefined

afterAll(() => stop())

const listening = async (port: number): Promise<{ url: string; webSocketDebuggerUrl: string }[] | null> => {
  try {
    const response = await fetch(`http://127.0.0.1:${port}/json/list`, { signal: AbortSignal.timeout(1000) })
    return (await response.json()) as { url: string; webSocketDebuggerUrl: string }[]
  } catch {
    return null
  }
}

test.skipIf(!present)(
  'the packaged app refuses the DevTools env port and boots packaged',
  async () => {
    mkdirSync(TMP, { recursive: true })
    const dir = mkdtempSync(join(TMP, 'packaged-'))
    const [envPort, argPort] = [await freePort(), await freePort()]
    const child = spawn(BINARY, [`--remote-debugging-port=${argPort}`], {
      stdio: 'ignore',
      env: {
        ...process.env,
        HERMES_DESKTOP_USER_DATA_DIR: join(dir, 'user-data'),
        HERMES_HOME: join(dir, 'home'),
        HERMES_DESKTOP_HERMES: join(FIXTURE, 'hermes'),
        HERMES_DESKTOP_CDP_PORT: String(envPort),
        HERMES_DESKTOP_SKIP_QUIT_CONFIRM: '1',
        STANDIN_DIR: join(dir, 'standin'),
      },
    })
    stop = async () => {
      if (child.exitCode === null) child.kill('SIGKILL')
      // The test can end while the app's `gateway ensure` is still starting the stand-in backend,
      // which outlives the app by design: let every ensure client finish, then stop what it started.
      const standin = join(dir, 'standin')
      const ensuring = (): number[] =>
        existsSync(standin)
          ? readdirSync(standin)
              .filter(name => name.startsWith('ensure-'))
              .map(name => Number(readFileSync(join(standin, name), 'utf8')))
          : []
      await until(() => !ensuring().some(alive) || null, 10_000, 'the ensure clients to finish')
      stopStandins(dir)
    }
    const targets = await until(
      async () => (await listening(argPort))?.find(t => t.url.endsWith('index.html')),
      30_000,
      'the packaged window',
    )
    expect(await listening(envPort)).toBeNull()
    const page = await Page.open(targets.webSocketDebuggerUrl, targets.url)
    const boot = await until(
      () => page.eval<{ packaged: boolean } | null>('window.hermes?.boot ?? null'),
      10_000,
      'the bridge',
    )
    expect(boot.packaged).toBe(true)
    page.close()
  },
  60_000,
)
