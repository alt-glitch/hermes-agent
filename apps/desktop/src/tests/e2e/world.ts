/**
 * The renderer inside the real app: Electron (`apps/desktop/dist/main.js`) loading the built
 * renderer (`apps/desktop/dist/renderer/index.html`), against the real Hermes backend (the
 * worktree's `hermes`, `gateway attach --start`) whose model is the scripted fake provider
 * (`tests/e2e/fake_provider.py`). Needs a display: run under `xvfb-run` (`just desktop
 * renderer-e2e`), after `just desktop build` and `just desktop renderer`.
 *
 * A world is one private Hermes home, one fake provider and the app processes launched on them.
 * The backend outlives the app by design; `close()` stops it with everything else.
 */

import { spawn, spawnSync, type ChildProcess } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { createInterface } from 'node:readline'

import { field, parseJson } from '@hermes/wire'

import { stopGateways } from '../../../tests/e2e/fixture/real-backend.ts'
import { freePort, killGroup, until } from '../../../tests/e2e/harness.ts'

export { until }

const DESKTOP = join(import.meta.dir, '..', '..', '..')
const REPO = join(DESKTOP, '..', '..')
const ELECTRON = join(DESKTOP, 'node_modules', 'electron', 'dist', 'electron')
const PYTHON = join(REPO, '.venv', 'bin', 'python')
export const HERMES = join(REPO, '.venv', 'bin', 'hermes')
export const RENDERER = join(DESKTOP, 'dist', 'renderer', 'index.html')
const TMP = process.env['DESKTOP_UI_TEST_TMP'] ?? '/home/dev/workspaces/_refs/tmp/desktop-ui/e2e'

/** One step of the fake provider's script (see `tests/e2e/fake_provider.py`). */
export type Step = Readonly<Record<string, unknown>>

export interface Launch {
  /** A URL passed as an ordinary positional argument by the OS. */
  readonly deepLink?: string
  /** UI preferences written before the launch (`ui-preferences.json`), e.g. the shell. */
  readonly prefs?: Readonly<Record<string, string>>
  readonly env?: Readonly<Record<string, string>>
  /** An Electron test entry which sets up native dependencies before importing dist/main.js. */
  readonly entry?: string
  /** The packaged binary instead of Electron on the tree. */
  readonly binary?: string
  /** Chromium switches for the app (e.g. a fake microphone). */
  readonly switches?: readonly string[]
}

/** The guidance ledger (telemetry/consent.ts LEDGER_KEY) with both first-launch splashes decided. */
const GUIDANCE = 'hermes.desktop.guidance.v1'
const SPLASHES_SEEN = JSON.stringify({ renameSplash: 'seen', firstTimeSplash: 'seen' })

export class World {
  readonly dir: string
  readonly home: string
  readonly userData: string
  /** The fake provider's OpenAI-compatible base URL. */
  readonly baseUrl: string
  readonly #provider: ChildProcess
  readonly #apps: ChildProcess[] = []
  output = ''

  private constructor(dir: string, provider: ChildProcess, port: number) {
    this.dir = dir
    this.baseUrl = `http://127.0.0.1:${port}/v1`
    this.home = join(dir, 'home')
    this.userData = join(dir, 'user-data')
    this.#provider = provider
  }

  /** A fresh home whose model is the fake provider playing `steps`; with `configured: false` the
   *  home has no provider set up (the fake provider still runs, for the person to set up). */
  static async create(
    steps: readonly Step[] | ((dir: string) => readonly Step[]),
    options: { readonly aux?: string; readonly configured?: boolean } = {},
  ): Promise<World> {
    mkdirSync(TMP, { recursive: true })
    const dir = mkdtempSync(join(TMP, 'w-'))
    const script = join(dir, 'steps.json')
    writeFileSync(script, JSON.stringify(typeof steps === 'function' ? steps(dir) : steps))
    const args = [
      join(REPO, 'tests', 'e2e', 'fake_provider.py'),
      '--script',
      script,
      '--log',
      join(dir, 'requests.jsonl'),
    ]
    if (options.aux !== undefined) args.push('--aux-text', options.aux)
    const provider = spawn(PYTHON, args, { stdio: ['ignore', 'pipe', 'inherit'] })
    const line = await new Promise<string>((resolve, reject) => {
      if (provider.stdout === null) return reject(new Error('no provider stdout'))
      const lines = createInterface({ input: provider.stdout })
      lines.once('line', resolve)
      provider.once('exit', code => reject(new Error(`fake provider exited ${code}`)))
    })
    const { port } = JSON.parse(line) as { port: number }
    const world = new World(dir, provider, port)
    mkdirSync(world.home, { recursive: true })
    if (options.configured === false) return world
    writeFileSync(
      join(world.home, 'config.yaml'),
      `model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:${port}/v1\n`,
    )
    writeFileSync(join(world.home, '.env'), 'OPENAI_API_KEY=sk-fake-key-for-tests\n')
    return world
  }

  /** A conversation stored before the app starts: `hermes chat -q` (one provider step each). */
  seed(prompt: string): void {
    const result = spawnSync(HERMES, ['chat', '-Q', '-q', prompt], {
      env: { ...process.env, HERMES_HOME: this.home, TZ: 'UTC' },
      cwd: this.home,
      encoding: 'utf8',
      timeout: 60_000,
    })
    if (result.status !== 0) throw new Error(`seed failed: ${result.stderr}`)
  }

  /** The requests the fake provider received, in order. */
  requests(): { path: string; body: Record<string, unknown> }[] {
    const log = join(this.dir, 'requests.jsonl')
    if (!existsSync(log)) return []
    // The stand-in provider appends while a test reads: a last line without its newline is still
    // being written (a test polling for a request read half of one: "Unterminated string").
    const lines = readFileSync(log, 'utf8').split('\n')
    lines.pop()
    return lines
      .filter(line => line !== '')
      .map(line => JSON.parse(line) as { path: string; body: Record<string, unknown> })
  }

  /** Starts the app; resolves with its first window once the renderer has mounted. */
  async launch(options: Launch = {}): Promise<AppWindow> {
    const preferences = join(this.home, 'ui-preferences.json')
    if (options.prefs !== undefined || !existsSync(preferences)) {
      // A test meets the first launch's guide only when it asks to (`prefs` without the ledger):
      // the splash would cover the window every other test drives.
      const values = { [GUIDANCE]: SPLASHES_SEEN, ...options.prefs }
      writeFileSync(preferences, JSON.stringify({ version: 1, generation: 'e2e', revision: 1, values }))
    }
    const port = await freePort()
    const url = `file://${RENDERER}`
    const packaged = options.binary !== undefined
    const child = spawn(
      options.binary ?? ELECTRON,
      [
        ...(options.switches ?? []),
        ...(packaged ? [`--remote-debugging-port=${port}`] : [options.entry ?? DESKTOP]),
        ...(options.deepLink ? [options.deepLink] : []),
      ],
      {
        // Its own process group: close() takes Chromium's helpers with it.
        detached: true,
        stdio: ['ignore', 'pipe', 'pipe'],
        env: {
          ...process.env,
          HERMES_DESKTOP_USER_DATA_DIR: this.userData,
          HERMES_HOME: this.home,
          HERMES_DESKTOP_HERMES: HERMES,
          HERMES_DESKTOP_SKIP_QUIT_CONFIRM: '1',
          ...(packaged ? {} : { HERMES_DESKTOP_DEV_SERVER: url, HERMES_DESKTOP_CDP_PORT: String(port) }),
          TZ: 'UTC',
          // No test reaches the real Nous Portal (Connections reads its public app catalogue on open): a
          // closed local port unless the test brings its own stand-in.
          HERMES_PORTAL_BASE_URL: 'http://127.0.0.1:9',
          ...options.env,
        },
      },
    )
    child.stdout?.on('data', chunk => (this.output += String(chunk)))
    child.stderr?.on('data', chunk => (this.output += String(chunk)))
    this.#apps.push(child)
    const startedAt = performance.now()
    const window = await AppWindow.first(port, packaged ? 'index.html' : url)
    return Object.assign(window, { startedAt, process: child })
  }

  /** Run the regular second-instance handoff to this world's running Electron. */
  openLink(link: string): void {
    const child = spawn(ELECTRON, [DESKTOP, link], {
      detached: true,
      stdio: 'ignore',
      env: {
        ...process.env,
        HERMES_DESKTOP_USER_DATA_DIR: this.userData,
        HERMES_HOME: this.home,
        HERMES_DESKTOP_HERMES: HERMES,
      },
    })
    this.#apps.push(child)
  }

  backendPid(): number {
    const record = parseJson(readFileSync(join(this.home, 'rpc', 'endpoint.json'), 'utf8'))
    const pid = field(field(record, 'process'), 'pid')
    if (typeof pid !== 'number' || !Number.isSafeInteger(pid) || pid <= 1)
      throw new Error('Missing backend PID')
    return pid
  }

  /** Quits every app, its gateways and the provider. */
  close(): void {
    // The whole group of each app, quit or not: a SIGKILL to the main process alone left its GPU and
    // network helpers running, re-parented to init.
    for (const app of this.#apps) killGroup(app)
    try {
      stopGateways(this.dir)
    } finally {
      this.#provider.kill('SIGTERM')
    }
  }
}

/** One DevTools target: calls, and the console lines and uncaught errors it reported. */

/** The page's JavaScript context went away under an evaluation (a reload or navigation). */
export class ContextLost extends Error {}

export class Page {
  readonly url: string
  readonly logs: string[] = []
  readonly #socket: WebSocket
  readonly #pending = new Map<number, (message: Record<string, unknown>) => void>()
  #next = 1

  private constructor(url: string, socket: WebSocket) {
    this.url = url
    this.#socket = socket
    socket.addEventListener('message', event => {
      const message = JSON.parse(String(event.data)) as Record<string, unknown>
      const id = message['id']
      if (typeof id === 'number') this.#pending.get(id)?.(message)
      else this.#record(message)
    })
  }

  static async open(webSocketDebuggerUrl: string, url: string): Promise<Page> {
    const socket = new WebSocket(webSocketDebuggerUrl)
    await new Promise((resolve, reject) => {
      socket.addEventListener('open', resolve, { once: true })
      socket.addEventListener('error', reject, { once: true })
    })
    const page = new Page(url, socket)
    // Enabling replays what the page logged before we attached.
    await page.call('Runtime.enable', {})
    return page
  }

  #record(message: Record<string, unknown>): void {
    const params = message['params'] as Record<string, unknown> | undefined
    if (message['method'] === 'Runtime.consoleAPICalled' && params !== undefined) {
      const args = (params['args'] as { value?: unknown; description?: string }[]) ?? []
      this.logs.push(
        `${String(params['type'])}: ${args.map(a => a.description ?? JSON.stringify(a.value)).join(' ')}`,
      )
    } else if (message['method'] === 'Runtime.exceptionThrown' && params !== undefined) {
      const details = params['exceptionDetails'] as { exception?: { description?: string }; text?: string }
      this.logs.push(`uncaught: ${details.exception?.description ?? details.text ?? ''}`)
    }
  }

  async eval<T = unknown>(expression: string): Promise<T> {
    const message = await this.call('Runtime.evaluate', {
      expression,
      awaitPromise: true,
      returnByValue: true,
    })
    // A reload or navigation in flight answers with a protocol error instead of a result.
    const failure = message['error'] as { message?: string } | undefined
    if (failure !== undefined) throw new ContextLost(failure.message ?? 'Runtime.evaluate failed')
    const result = message['result'] as {
      result?: { value?: unknown }
      exceptionDetails?: { exception?: { description?: string } }
    }
    if (result.exceptionDetails !== undefined) {
      throw new Error(result.exceptionDetails.exception?.description ?? 'evaluation failed')
    }
    return result.result?.value as T
  }

  async call(method: string, params: Record<string, unknown>): Promise<Record<string, unknown>> {
    const id = this.#next++
    const reply = new Promise<Record<string, unknown>>((resolve, reject) => {
      this.#pending.set(id, resolve)
      setTimeout(() => reject(new Error(`no reply to ${method}`)), 15_000).unref()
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

/** One window of the app, driven over the DevTools protocol. */
export class AppWindow {
  readonly page: Page
  readonly port: number
  startedAt = 0
  process: ChildProcess | null = null

  constructor(page: Page, port: number) {
    this.page = page
    this.port = port
  }

  static async targets(port: number): Promise<{ type: string; url: string; webSocketDebuggerUrl: string }[]> {
    try {
      const response = await fetch(`http://127.0.0.1:${port}/json/list`, {
        signal: AbortSignal.timeout(2000),
      })
      return (await response.json()) as { type: string; url: string; webSocketDebuggerUrl: string }[]
    } catch {
      return []
    }
  }

  static async first(port: number, url: string, ms = 60_000): Promise<AppWindow> {
    const target = await until(
      async () => (await AppWindow.targets(port)).find(t => t.type === 'page' && t.url.includes(url)),
      ms,
      'the first window',
    )
    const page = await Page.open(target.webSocketDebuggerUrl, target.url)
    return new AppWindow(page, port)
  }

  eval<T = unknown>(expression: string): Promise<T> {
    return this.page.eval<T>(expression)
  }

  /** Waits until `expression` is truthy in the page; resolves with its value. */
  /** Ask the app to quit. The window may close before it answers the evaluation that asks, so no answer is
   * awaited: the caller waits for the process to exit and checks its code. */
  requestQuit(): void {
    void this.eval("window.hermes.send('app.quit')").catch(() => undefined)
  }

  waitFor<T>(expression: string, what: string, ms = 30_000): Promise<T> {
    return until(
      async () => {
        const value = await this.page
          .eval<T | null | false>(`(() => { try { return ${expression} } catch { return null } })()`)
          // The page is reloading: ask again once the new document answers.
          .catch((error: unknown) => {
            if (error instanceof ContextLost) return null
            throw error
          })
        return value === false || value === '' ? null : value
      },
      ms,
      what,
    )
  }

  /** Visible text of the element `selector` matches, or null. */
  text(selector: string): Promise<string | null> {
    return this.eval<string | null>(`document.querySelector(${JSON.stringify(selector)})?.innerText ?? null`)
  }

  /** Clicks the first element whose accessible name or text is `name` (role optional). */
  async click(selector: string): Promise<void> {
    const ok = await this.eval<boolean>(
      `(() => { const el = document.querySelector(${JSON.stringify(selector)}); if (!el) return false; el.click(); return true })()`,
    )
    if (!ok) throw new Error(`nothing to click at ${selector}`)
  }

  /** Presses Ctrl (and Shift) with a letter, as a user does for a shortcut (Linux's Mod). */
  async chord(letter: string, shift = false): Promise<void> {
    const base = {
      key: letter.toLowerCase(),
      code: 'Key' + letter.toUpperCase(),
      windowsVirtualKeyCode: letter.toUpperCase().charCodeAt(0),
      modifiers: shift ? 10 : 2,
    }
    await this.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...base })
    await this.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...base })
  }

  /** Types `text` into the focused element as keystrokes (DevTools input). */
  async type(text: string): Promise<void> {
    await this.page.call('Input.insertText', { text })
  }

  async press(key: 'Enter' | 'Escape' | 'Tab' | 'ArrowRight', modifiers = 0): Promise<void> {
    const codes = { Enter: 13, Escape: 27, Tab: 9, ArrowRight: 39 }
    const base = { key, code: key, windowsVirtualKeyCode: codes[key], modifiers }
    await this.page.call('Input.dispatchKeyEvent', {
      type: 'rawKeyDown',
      ...base,
      ...(key === 'Enter' ? { text: '\r' } : {}),
    })
    if (key === 'Enter') await this.page.call('Input.dispatchKeyEvent', { type: 'char', ...base, text: '\r' })
    await this.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...base })
  }

  /** A PNG of the window as it is drawn now. */
  async screenshot(path: string): Promise<void> {
    const shot = (await this.page.call('Page.captureScreenshot', { format: 'png' })) as {
      result?: { data?: string }
    }
    writeFileSync(path, Buffer.from(shot.result?.data ?? '', 'base64'))
  }

  close(): void {
    this.page.close()
  }
}
