/**
 * The AppImage updating itself from a feed, with the real images (`just desktop update-matrix OUT`: a
 * bundled-variant AppImage at 0.0.1 and a feed holding 0.0.2) and a local feed server that answers
 * range requests as the release bucket does. The matrix:
 * - an older image finds the newer one, installs it in place of itself (the file renamed to the new
 *   version, the old one gone, the bytes the feed's) and starts it;
 * - the newest image finds nothing to do;
 * - a download that does not match the feed's checksum fails, and the running image stays as it was;
 * - an unreachable feed fails the check with a message, and nothing changes;
 * - with no override the image knows it is an AppImage of its own (`ownAppImage` on the real runtime's
 *   APPIMAGE/APPDIR) and checks the feed it was built with, instead of saying it cannot update.
 *
 * Opt-in: `HERMES_DESKTOP_UPDATE_MATRIX=OUT`, under a display (xvfb-run).
 */

import { afterEach, expect, test } from 'bun:test'
import { spawn, spawnSync, type ChildProcess } from 'node:child_process'
import { createHash } from 'node:crypto'
import {
  copyFileSync,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  statSync,
} from 'node:fs'
import { basename, join } from 'node:path'
import { FIXTURE, freePort, Page, stopStandins, TMP, until } from './harness.ts'

const MATRIX = process.env['HERMES_DESKTOP_UPDATE_MATRIX'] ?? ''
const wanted = process.platform === 'linux' && MATRIX !== '' && existsSync(join(MATRIX, 'feed'))
const image = (dir: string): string => {
  const name = readdirSync(dir).find(entry => entry.endsWith('.AppImage'))
  if (name === undefined) throw new Error(`no AppImage in ${dir}`)
  return join(dir, name)
}
const sha512 = (path: string): string => createHash('sha512').update(readFileSync(path)).digest('base64')

const cleanups: (() => Promise<void> | void)[] = []
afterEach(async () => {
  for (const cleanup of cleanups.splice(0).toReversed()) await cleanup()
})

/** The feed directory over HTTP, single byte ranges included; `yml` replaces the channel file's text. */
function serveFeed(dir: string, yml?: (text: string) => string): string {
  const server = Bun.serve({
    port: 0,
    hostname: '127.0.0.1',
    fetch(request) {
      const name = decodeURIComponent(new URL(request.url).pathname.slice(1))
      const path = join(dir, basename(name))
      if (name === '' || !existsSync(path)) return new Response('not found', { status: 404 })
      if (name.endsWith('.yml')) {
        const text = readFileSync(path, 'utf8')
        return new Response(yml === undefined ? text : yml(text))
      }
      const size = statSync(path).size
      const range = /^bytes=(\d+)-(\d*)$/.exec(request.headers.get('range') ?? '')
      if (range === null) return new Response(Bun.file(path))
      const start = Number(range[1])
      const end = range[2] === '' ? size - 1 : Math.min(Number(range[2]), size - 1)
      return new Response(Bun.file(path).slice(start, end + 1), {
        status: 206,
        headers: { 'content-range': `bytes ${start}-${end}/${size}`, 'accept-ranges': 'bytes' },
      })
    },
  })
  cleanups.push(() => void server.stop(true))
  return `http://127.0.0.1:${server.port}/`
}

interface Running {
  readonly child: ChildProcess
  readonly page: Page
  readonly folder: string
  invoke<T>(channel: string, payload?: unknown): Promise<T>
  /** `invoke` for a call that outlasts one DevTools call (10 s): started in the page, its result watched. */
  settle<T>(channel: string, ms: number): Promise<T>
}

/** A copy of `source` in a folder of its own, started against `feed` (null: the feed it was built with). */
async function launch(source: string, feed: string | null): Promise<Running> {
  mkdirSync(TMP, { recursive: true })
  const dir = mkdtempSync(join(TMP, 'appimage-update-'))
  const folder = join(dir, 'apps')
  mkdirSync(folder)
  const copy = join(folder, basename(source))
  copyFileSync(source, copy)
  spawnSync('chmod', ['+x', copy])
  const port = await freePort()
  const inherited = Object.fromEntries(
    Object.entries(process.env).filter(([name]) => name !== 'HERMES_DESKTOP_UPDATE_FEED'),
  )
  const env = {
    ...inherited,
    ...(feed === null ? {} : { HERMES_DESKTOP_UPDATE_FEED: feed }),
    HERMES_DESKTOP_USER_DATA_DIR: join(dir, 'user-data'),
    HERMES_HOME: join(dir, 'home'),
    HERMES_DESKTOP_HERMES: join(FIXTURE, 'hermes'),
    HERMES_DESKTOP_SKIP_QUIT_CONFIRM: '1',
    STANDIN_DIR: join(dir, 'standin'),
    XDG_CACHE_HOME: join(dir, 'cache'),
  }
  const child = spawn(copy, [`--remote-debugging-port=${port}`], { stdio: 'ignore', env })
  cleanups.push(() => {
    if (child.exitCode === null) child.kill('SIGKILL')
    // The installed update is started by the old process: stop whatever runs from this folder.
    spawnSync('pkill', ['-KILL', '-f', folder])
    stopStandins(dir)
  })
  const target = await until(
    async () => {
      try {
        const list = (await (
          await fetch(`http://127.0.0.1:${port}/json/list`, { signal: AbortSignal.timeout(1000) })
        ).json()) as { url: string; webSocketDebuggerUrl: string }[]
        return list.find(t => t.url.endsWith('index.html'))
      } catch {
        return null
      }
    },
    60_000,
    'the window',
  )
  const page = await Page.open(target.webSocketDebuggerUrl, target.url)
  await until(
    async () => (await page.eval<boolean>('window.hermes?.boot !== undefined')) || null,
    20_000,
    'the bridge',
  )
  return {
    child,
    page,
    folder,
    invoke: <T>(channel: string, payload?: unknown) =>
      page.eval<T>(
        `window.hermes.invoke(${[channel, ...(payload === undefined ? [] : [payload])].map(v => JSON.stringify(v)).join(', ')})`,
      ),
    settle: async <T>(channel: string, ms: number) => {
      await page.eval(
        `window.__settled = null; window.hermes.invoke(${JSON.stringify(channel)}).then(` +
          `value => (window.__settled = { value }), error => (window.__settled = { error: String(error) })); true`,
      )
      const settled = await until(
        async () => await page.eval<{ value?: T; error?: string } | null>('window.__settled'),
        ms,
        channel,
      )
      if (settled.error !== undefined) throw new Error(settled.error)
      return settled.value as T
    },
  }
}

interface Status {
  state: string
  current?: string
  next?: string
  code?: string
  message?: string
}

test.skipIf(!wanted)(
  'an older AppImage installs the newer one in its place and starts it',
  async () => {
    const feedDir = join(MATRIX, 'feed')
    const app = await launch(image(join(MATRIX, 'old')), serveFeed(feedDir))
    const checked = await app.invoke<Status>('updates.check', { force: true })
    expect(checked).toMatchObject({ state: 'available', current: '0.0.1', next: '0.0.2' })
    const exited = new Promise<number | null>(resolve => app.child.once('exit', resolve))
    void app.invoke<Status>('updates.apply').catch(() => null) // the page goes away with the app
    await exited
    const installed = await until(
      () => readdirSync(app.folder).find(name => name.includes('0.0.2')) ?? null,
      60_000,
      'the new image in place',
    )
    expect(readdirSync(app.folder)).toEqual([installed])
    expect(sha512(join(app.folder, installed))).toBe(sha512(image(feedDir)))
    await until(
      () => spawnSync('pgrep', ['-f', join(app.folder, installed)]).status === 0 || null,
      60_000,
      'the new version to start',
    )
  },
  240_000,
)

test.skipIf(!wanted)(
  'the newest AppImage finds nothing to install',
  async () => {
    const feedDir = join(MATRIX, 'feed')
    const app = await launch(image(feedDir), serveFeed(feedDir))
    expect(await app.invoke<Status>('updates.check', { force: true })).toMatchObject({
      state: 'idle',
      current: '0.0.2',
    })
  },
  120_000,
)

test.skipIf(!wanted)(
  'a download that does not match the feed checksum leaves the running AppImage in place',
  async () => {
    const feedDir = join(MATRIX, 'feed')
    const wrong = createHash('sha512').update('not the image').digest('base64')
    const feed = serveFeed(feedDir, text => text.replace(/sha512: \S+/g, `sha512: ${wrong}`))
    const app = await launch(image(join(MATRIX, 'old')), feed)
    const before = readdirSync(app.folder)
    const digest = sha512(join(app.folder, before[0] ?? ''))
    expect(await app.invoke<Status>('updates.check', { force: true })).toMatchObject({ state: 'available' })
    // The whole image is downloaded before its checksum can disagree: longer than one DevTools call under load.
    const applied = await app.settle<Status>('updates.apply', 180_000)
    expect(applied).toMatchObject({ state: 'failed', code: 'apply-failed' })
    expect(app.child.exitCode).toBeNull()
    expect(readdirSync(app.folder)).toEqual(before)
    expect(sha512(join(app.folder, before[0] ?? ''))).toBe(digest)
  },
  240_000,
)

test.skipIf(!wanted)(
  'an unreachable feed fails the check with a message and changes nothing',
  async () => {
    const closed = `http://127.0.0.1:${await freePort()}/`
    const app = await launch(image(join(MATRIX, 'old')), closed)
    const before = readdirSync(app.folder)
    const checked = await app.invoke<Status>('updates.check', { force: true })
    expect(checked.state).toBe('failed')
    expect(checked.code).toBe('check-failed')
    expect(checked.message ?? '').not.toBe('')
    expect(readdirSync(app.folder)).toEqual(before)
  },
  120_000,
)

test.skipIf(!wanted)(
  'without an override the image updates from its own feed, as an AppImage of its own',
  async () => {
    const app = await launch(image(join(MATRIX, 'old')), null)
    const checked = await app.invoke<Status>('updates.check', { force: true })
    // The baked feed (https://updates.invalid) does not resolve: a feed check that fails, not "unsupported".
    expect(checked).toMatchObject({ state: 'failed', code: 'check-failed' })
  },
  120_000,
)
