/**
 * Launches the real built app (Electron, `dist/main.js`) against the stand-in renderer and the
 * stand-in backend, with a private user-data dir and Hermes home, and drives its pages over the
 * DevTools protocol. Needs a display: run under `xvfb-run` (`just desktop e2e`).
 */

import { spawn, spawnSync } from 'node:child_process'
import type { ChildProcess } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:net'
import { dirname, join } from 'node:path'
import { channels } from '@hermes/desktop-ipc'

export const ROOT = join(import.meta.dir, '..', '..')
export const ELECTRON = join(ROOT, 'node_modules', 'electron', 'dist', 'electron')
export const FIXTURE = join(import.meta.dir, 'fixture')
export const RENDERER_URL = `file://${join(FIXTURE, 'index.html')}`
export const TMP = process.env['DESKTOP_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-main'

/**
 * The packaged Linux build the packaged tests launch: `HERMES_DESKTOP_PACKAGED` when set (an
 * AppImage, the deb's `/opt/Hermes/hermes`, or an unpacked folder's binary), else the folder
 * `just desktop package --linux --dir` writes. Null off Linux or when that file does not exist.
 */
export const PACKAGED: string | null = ((): string | null => {
  const binary = process.env['HERMES_DESKTOP_PACKAGED'] ?? join(ROOT, 'release', 'linux-unpacked', 'Hermes')
  return process.platform === 'linux' && existsSync(binary) ? binary : null
})()

/** The packaged build's `resources/install-stamp.json`; an AppImage's is extracted from the image. */
export function packagedStamp(binary: string): { readonly commit: string } {
  let resources = join(dirname(binary), 'resources')
  if (binary.endsWith('.AppImage')) {
    mkdirSync(TMP, { recursive: true })
    const into = mkdtempSync(join(TMP, 'stamp-'))
    const run = spawnSync(binary, ['--appimage-extract', 'resources/install-stamp.json'], { cwd: into })
    if (run.status !== 0) throw new Error(`${binary} --appimage-extract: ${String(run.stderr)}`)
    resources = join(into, 'squashfs-root', 'resources')
  }
  return JSON.parse(readFileSync(join(resources, 'install-stamp.json'), 'utf8')) as { commit: string }
}

// The stand-in renderer records every push channel of the table (fixture/index.html).
writeFileSync(
  join(FIXTURE, 'pushes.js'),
  `window.PUSH_CHANNELS = ${JSON.stringify(
    Object.entries(channels)
      .filter(([, row]) => row.kind === 'push')
      .map(([name]) => name),
  )}\n`,
)

export function freePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const server = createServer()
    server.once('error', reject)
    server.listen(0, '127.0.0.1', () => {
      const address = server.address()
      server.close(() => resolve(typeof address === 'object' && address !== null ? address.port : 0))
    })
  })
}

export async function until<T>(
  probe: () => T | null | undefined | Promise<T | null | undefined>,
  ms: number,
  what: string,
): Promise<T> {
  const deadline = Date.now() + ms
  for (;;) {
    // oxlint-disable-next-line no-await-in-loop -- polling
    const value = await probe()
    if (value !== null && value !== undefined) return value
    if (Date.now() > deadline) throw new Error(`timed out waiting for ${what}`)
    // oxlint-disable-next-line no-await-in-loop
    await Bun.sleep(25)
  }
}

/** The page went away (its window closed, the app quit) before it answered `what`. */
export class PageClosed extends Error {
  constructor(what: string) {
    super(`the page closed before replying to ${what}`)
  }
}

/** A page of the running app, driven over the DevTools protocol. */
export class Page {
  readonly url: string
  readonly #socket: WebSocket
  readonly #pending = new Map<
    number,
    { resolve: (message: Record<string, unknown>) => void; reject: (error: Error) => void; what: string }
  >()
  #next = 1

  private constructor(url: string, socket: WebSocket) {
    this.url = url
    this.#socket = socket
    socket.addEventListener('message', event => {
      const message = JSON.parse(String(event.data)) as Record<string, unknown>
      const id = message['id']
      if (typeof id === 'number') this.#pending.get(id)?.resolve(message)
    })
    // A page that goes away (its window closed, the app quit) answers nothing more: say so now
    // rather than after the reply timeout.
    socket.addEventListener('close', () => {
      for (const { reject, what } of this.#pending.values()) reject(new PageClosed(what))
      this.#pending.clear()
    })
  }

  static async open(webSocketDebuggerUrl: string, url: string): Promise<Page> {
    const socket = new WebSocket(webSocketDebuggerUrl)
    await new Promise((resolve, reject) => {
      socket.addEventListener('open', resolve, { once: true })
      socket.addEventListener('error', reject, { once: true })
    })
    return new Page(url, socket)
  }

  /** Evaluates `expression` in the page (awaiting a promise) and returns its JSON value. */
  async eval<T = unknown>(expression: string): Promise<T> {
    const message = await this.call(
      'Runtime.evaluate',
      { expression, awaitPromise: true, returnByValue: true },
      `Runtime.evaluate of ${expression.length > 80 ? `${expression.slice(0, 80)}...` : expression}`,
    )
    const result = message['result'] as {
      result?: { value?: unknown }
      exceptionDetails?: { exception?: { description?: string } }
    }
    if (result.exceptionDetails !== undefined) {
      throw new Error(result.exceptionDetails.exception?.description ?? 'evaluation failed')
    }
    return result.result?.value as T
  }

  /**
   * Evaluates an expression that ends this page (a quit). Its reply may never leave the app: the
   * page can close first, which DevTools does not order after the reply. Either counts; the caller
   * proves the effect (the app exited, and with what code).
   */
  async evalEnding(expression: string): Promise<void> {
    try {
      await this.eval(expression)
    } catch (error) {
      if (!(error instanceof PageClosed)) throw error
    }
  }

  /** One DevTools protocol call on this target. */
  async call(
    method: string,
    params: Record<string, unknown>,
    what = method,
  ): Promise<Record<string, unknown>> {
    const id = this.#next++
    const reply = new Promise<Record<string, unknown>>((resolve, reject) => {
      this.#pending.set(id, { resolve, reject, what })
      setTimeout(
        () => reject(new Error(`no reply to ${what} (DevTools socket state ${this.#socket.readyState})`)),
        10_000,
      ).unref()
    })
    this.#socket.send(JSON.stringify({ id, method, params }))
    try {
      return await reply
    } finally {
      this.#pending.delete(id)
    }
  }

  close(): void {
    this.#socket.close()
  }
}

export interface AppOptions {
  readonly env?: Readonly<Record<string, string>>
  readonly args?: readonly string[]
  /** Reuse another launch's user-data dir and home (a second launch). */
  readonly dir?: string
  /** Runs before the app starts, with its Hermes home (to write a config.yaml). */
  readonly prepare?: (home: string) => void
}

export class App {
  readonly dir: string
  readonly userData: string
  readonly home: string
  readonly cdpPort: number
  readonly process: ChildProcess
  readonly startedAt: number
  output = ''
  readonly exited: Promise<number | null>

  constructor(dir: string, cdpPort: number, child: ChildProcess) {
    this.dir = dir
    this.userData = join(dir, 'user-data')
    this.home = join(dir, 'home')
    this.cdpPort = cdpPort
    this.process = child
    this.startedAt = performance.now()
    child.stdout?.on('data', chunk => (this.output += String(chunk)))
    child.stderr?.on('data', chunk => (this.output += String(chunk)))
    this.exited = new Promise(resolve => {
      child.once('exit', code => resolve(code))
      // A process that never started never exits: report it as a failed run instead of hanging.
      child.once('error', error => {
        this.output += `spawn failed: ${String(error)}\n`
        resolve(-1)
      })
    })
  }

  static async launch(options: AppOptions = {}): Promise<App> {
    const dir = options.dir ?? mkdtempSync(join(TMP, 'e2e-'))
    mkdirSync(join(dir, 'home'), { recursive: true })
    options.prepare?.(join(dir, 'home'))
    const cdpPort = await freePort()
    const child = spawn(ELECTRON, [ROOT, ...(options.args ?? [])], {
      // Its own process group: kill() takes Chromium's helpers and the ssh stand-ins it started with it.
      detached: true,
      stdio: ['ignore', 'pipe', 'pipe'],
      env: {
        ...process.env,
        HERMES_DESKTOP_USER_DATA_DIR: join(dir, 'user-data'),
        HERMES_HOME: join(dir, 'home'),
        HERMES_DESKTOP_DEV_SERVER: RENDERER_URL,
        HERMES_DESKTOP_HERMES: join(FIXTURE, 'hermes'),
        HERMES_DESKTOP_CDP_PORT: String(cdpPort),
        HERMES_DESKTOP_SKIP_QUIT_CONFIRM: '1',
        STANDIN_DIR: join(dir, 'standin'),
        ...options.env,
      },
    })
    return new App(dir, cdpPort, child)
  }

  /** The DevTools targets of our pages (the stand-in renderer). */
  async targets(): Promise<{ id: string; url: string; webSocketDebuggerUrl: string }[]> {
    try {
      const response = await fetch(`http://127.0.0.1:${this.cdpPort}/json/list`, {
        signal: AbortSignal.timeout(2000),
      })
      const list = (await response.json()) as {
        id: string
        type: string
        url: string
        webSocketDebuggerUrl: string
      }[]
      return list.filter(target => target.type === 'page' && target.url.startsWith(RENDERER_URL))
    } catch {
      return []
    }
  }

  /** Waits for the first page whose `window.hermes` exists, and opens it. */
  async firstPage(ms = 20_000): Promise<Page> {
    const target = await until(async () => (await this.targets())[0], ms, 'the first window')
    const page = await Page.open(target.webSocketDebuggerUrl, target.url)
    await until(
      // `until` takes any value but null as done: a `false` must read as "not yet".
      async () =>
        (await page.eval<boolean>('typeof window.hermes === "object" && Array.isArray(window.received)')) ||
        null,
      ms,
      'the bridge',
    )
    return page
  }

  /** Every process descended from the app's main process, right now. */
  descendants(): number[] {
    const parents = new Map<number, number>()
    for (const entry of readdirSync('/proc')) {
      if (!/^\d+$/.test(entry)) continue
      try {
        const stat = readFileSync(`/proc/${entry}/stat`, 'utf8')
        const ppid = Number(stat.slice(stat.lastIndexOf(')') + 2).split(' ')[1])
        parents.set(Number(entry), ppid)
      } catch {
        // Gone while we looked.
      }
    }
    const root = this.process.pid ?? -1
    const found: number[] = []
    for (const pid of parents.keys()) {
      for (let p = parents.get(pid); p !== undefined && p > 1; p = parents.get(p)) {
        if (p === root) {
          found.push(pid)
          break
        }
      }
    }
    return found
  }

  /** Kills the app's whole process group: a SIGKILL to the main process alone left its GPU and network
   * helpers and its ssh stand-ins running, re-parented to init (a quit app may have left some too). */
  async kill(): Promise<void> {
    killGroup(this.process)
    await this.exited
  }
}

/** SIGKILL to every process in `child`'s group (it was spawned detached, so it leads one). */
export const killGroup = (child: ChildProcess): void => {
  if (child.pid === undefined) return
  try {
    process.kill(-child.pid, 'SIGKILL')
  } catch (error) {
    // ESRCH: the group is empty, everything in it has exited.
    if ((error as NodeJS.ErrnoException).code !== 'ESRCH') throw error
  }
}

export const alive = (pid: number): boolean => {
  try {
    const state = readFileSync(`/proc/${pid}/stat`, 'utf8').split(') ')[1]?.[0]
    return state !== undefined && state !== 'Z'
  } catch {
    return false
  }
}

/** Stops the detached stand-in backends a test started (they outlive the app by design). */
export function stopStandins(dir: string): void {
  const standin = join(dir, 'standin')
  let names: string[] = []
  try {
    names = readdirSync(standin)
  } catch {
    return
  }
  for (const name of names.filter(n => n.startsWith('backend-'))) {
    try {
      const { pid } = JSON.parse(readFileSync(join(standin, name), 'utf8')) as { pid: number }
      process.kill(pid, 'SIGKILL')
    } catch {
      // Already gone.
    }
  }
}

/** A real key chord on the test display (XTEST); DevTools-protocol keys skip main's shortcuts. */
export function pressKeys(...keysyms: string[]): void {
  const result = spawnSync('python3', ['-I', join(FIXTURE, 'xkey.py'), ...keysyms], { encoding: 'utf8' })
  if (result.status !== 0) throw new Error(`xkey failed: ${result.stderr}`)
}

/** A real mouse button click at a screen point (XTEST): 8 is back, 9 is forward. */
export function clickButton(button: number, x: number, y: number): void {
  const args = [
    '-I',
    join(FIXTURE, 'xkey.py'),
    '--button',
    String(button),
    String(Math.round(x)),
    String(Math.round(y)),
  ]
  const result = spawnSync('python3', args, { encoding: 'utf8' })
  if (result.status !== 0) throw new Error(`xkey failed: ${result.stderr}`)
}

export function describeProcess(pid: number): string {
  try {
    return `${pid} ${readFileSync(`/proc/${pid}/cmdline`, 'utf8').replaceAll('\0', ' ').slice(0, 120)}`
  } catch {
    return `${pid} (gone)`
  }
}

/**
 * Calls into one page's bridge the way the renderer would, and reads what main pushed to it
 * (the stand-in page records every push in `window.received`).
 */
export class Driver {
  readonly app: App
  readonly page: Page

  constructor(app: App, page: Page) {
    this.app = app
    this.page = page
  }

  /** The page asks the app to quit (`app.quit`); the caller awaits `app.exited`. */
  quit(): Promise<void> {
    return this.page.evalEnding(`window.hermes.send('app.quit')`)
  }

  invoke<T>(channel: string, params?: unknown): Promise<T> {
    return this.page.eval<T>(
      `window.hermes.invoke(${JSON.stringify(channel)}${params === undefined ? '' : `, ${JSON.stringify(params)}`})`,
    )
  }

  async send(channel: string, params?: unknown): Promise<void> {
    await this.page.eval(
      `window.hermes.send(${JSON.stringify(channel)}${params === undefined ? '' : `, ${JSON.stringify(params)}`})`,
    )
  }

  /** An invoke the main process must refuse; resolves with its error message. */
  refused(channel: string, params: unknown): Promise<string> {
    return this.page.eval<string>(
      `(async () => window.hermes.invoke(${JSON.stringify(channel)}, ${JSON.stringify(params)}))().then(() => 'accepted', e => String(e.message))`,
    )
  }

  /** A send main must refuse: the refusal lands in desktop.log. */
  async refusedSend(channel: string, params: unknown): Promise<void> {
    await this.send(channel, params)
    const log = join(this.app.home, 'logs', 'desktop.log')
    await until(
      () => (readFileSync(log, 'utf8').includes(`refused ${channel}`) ? true : null),
      5000,
      `refused ${channel}`,
    )
  }

  pushes(channel: string): Promise<unknown[]> {
    return this.page.eval<unknown[]>(
      `window.received.filter(r => r.channel === ${JSON.stringify(channel)}).map(r => r.payload)`,
    )
  }
}
