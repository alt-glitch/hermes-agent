/**
 * The backend: `python -m hermes.rpc --stdio` as a child, the wire on its stdin and stdout.
 *
 * Connection lifecycle as a table: `starting -> ready`, `ready -> lost` when the child exits,
 * `lost -> starting` on a restart (at most 3 in 60 s), and `failed` when it cannot start or the
 * budget is spent. Streams the UI follows survive a restart: `WireClient.attach` re-follows them
 * from their cursors.
 */

import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process'
import { appendFileSync, mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { lineTransport, WireClient, type Hello } from '@hermes/wire'

export type Connection =
  | { readonly s: 'starting' }
  | { readonly s: 'ready'; readonly hello: Hello }
  | { readonly s: 'lost'; readonly code: number | null }
  | { readonly s: 'failed'; readonly reason: string }

const MOVES: Readonly<Record<Connection['s'], readonly Connection['s'][]>> = {
  starting: ['ready', 'failed', 'lost'],
  ready: ['lost', 'failed'],
  lost: ['starting', 'failed'],
  failed: [],
}

export interface BackendOptions {
  readonly argv: readonly string[]
  readonly env: NodeJS.ProcessEnv
  readonly cwd: string
  readonly home: string
  readonly version: string
}

const RESTARTS = 3
const RESTART_WINDOW_MS = 60_000
const LOG_LINES = 200

export class Backend {
  readonly client: WireClient
  private child: ChildProcessWithoutNullStreams | null = null
  private state: Connection = { s: 'starting' }
  private readonly restarts: number[] = []
  private readonly log: string[] = []
  private stopping = false

  constructor(
    private readonly options: BackendOptions,
    private readonly changed: (connection: Connection) => void,
  ) {
    this.client = new WireClient({
      client: 'tui',
      version: options.version,
      onError: error => this.note(String(error)),
    })
  }

  get connection(): Connection {
    return this.state
  }

  /** The backend's last lines on stderr (for `/logs`). */
  lines(): readonly string[] {
    return this.log
  }

  private move(next: Connection): void {
    if (!MOVES[this.state.s].includes(next.s)) return
    this.state = next
    this.changed(next)
  }

  private note(line: string): void {
    this.log.push(line)
    if (this.log.length > LOG_LINES) this.log.shift()
    try {
      mkdirSync(join(this.options.home, 'logs'), { recursive: true })
      appendFileSync(
        join(this.options.home, 'logs', 'tui_gateway_crash.log'),
        `[tui-parent] ${new Date().toISOString()} ${line}\n`,
      )
    } catch {
      // logging is best effort
    }
  }

  start(): void {
    const [command, ...args] = this.options.argv
    if (command === undefined) {
      this.move({ s: 'failed', reason: 'no backend command' })
      return
    }
    const child = spawn(command, args, {
      cwd: this.options.cwd,
      env: this.options.env,
      stdio: ['pipe', 'pipe', 'pipe'],
    })
    this.child = child
    const { transport, push, end } = lineTransport(
      text => child.stdin.write(text),
      () => child.stdin.end(),
    )
    child.stdout.setEncoding('utf8')
    child.stdout.on('data', (chunk: string) => push(chunk))
    child.stderr.setEncoding('utf8')
    let partial = ''
    child.stderr.on('data', (chunk: string) => {
      partial += chunk
      const parts = partial.split('\n')
      partial = parts.pop() ?? ''
      for (const line of parts) if (line.trim() !== '') this.note(line)
    })
    child.stdin.on('error', () => undefined)
    child.on('error', error =>
      this.move({ s: 'failed', reason: `cannot start the backend: ${error.message}` }),
    )
    child.on('exit', code => {
      end(`backend exited (${code ?? 'signal'})`)
      if (this.child === child) this.child = null
      if (this.stopping) return
      this.move({ s: 'lost', code })
      this.restart()
    })
    this.client
      .attach(transport)
      .then(hello => this.move({ s: 'ready', hello }))
      .catch((error: Error) => this.note(`hello failed: ${error.message}`))
  }

  private restart(): void {
    const now = Date.now()
    while (this.restarts.length > 0 && now - (this.restarts[0] ?? 0) > RESTART_WINDOW_MS)
      this.restarts.shift()
    if (this.restarts.length >= RESTARTS) {
      this.move({ s: 'failed', reason: 'the backend stopped and could not be restarted' })
      return
    }
    this.restarts.push(now)
    this.move({ s: 'starting' })
    this.start()
  }

  /** The UI is quitting: a server that exits from now on (a signal from outside stops both) is not restarted,
   * while the wire still carries what the UI says on its way out. */
  leaving(): void {
    this.stopping = true
  }

  stop(): void {
    this.stopping = true
    this.client.detach('closing')
    const child = this.child
    if (child === null) return
    child.stdin.end()
    const timer = setTimeout(() => child.kill('SIGTERM'), 1500)
    timer.unref()
  }
}
