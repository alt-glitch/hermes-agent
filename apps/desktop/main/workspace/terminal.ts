/**
 * The main process's side of the embedded terminal (`ipc/features/terminal.ts`).
 *
 * Every PTY lives in the terminal host (`pty-host.ts`), one utility process started through the
 * child registry on the first terminal and restarted on the next one if it dies. Each terminal
 * belongs to the window that started it: only that window may use it, and it ends when that
 * window closes. Its life is the table in `step`:
 *
 *   starting --started--> running --exit--> exited
 *       \--failed--> gone      \---dispose (or window closed, or quit)---> gone
 *
 * Output and the exit are held until the window attaches (the last 1 MB of output), then sent
 * as they come. At quit (`close`) every terminal is killed with its whole session and the host
 * confirms before the registry stops the host itself.
 */

import { randomUUID } from 'node:crypto'
import { readlink, stat } from 'node:fs/promises'
import { dirname } from 'node:path'
import type { TerminalExit, TerminalOutput, TerminalStart } from '@hermes/desktop-ipc'
import type { Child, ChildRegistry } from '../children.ts'
import type { Logger } from '../log.ts'
import { run } from './git/run.ts'
import { lexical } from './paths.ts'
import type { FromHost, ToHost } from './pty-protocol.ts'
import type { ShellSpec } from './shell.ts'

export interface HostPort {
  post(message: ToHost): void
  onMessage(listener: (message: FromHost) => void): void
}

/** Starts the terminal host through the registry; throws `SpawnRefused` once Hermes is quitting. */
export type LaunchHost = (children: ChildRegistry) => { readonly child: Child; readonly port: HostPort }

export type Phase = 'starting' | 'running' | 'exited' | 'gone'
export type TerminalEvent = 'started' | 'failed' | 'exit' | 'dispose'

/** The lifecycle of one terminal; null means the event does not apply in that phase. */
export function step(phase: Phase, event: TerminalEvent): Phase | null {
  if (event === 'dispose') return phase === 'gone' ? null : 'gone'
  if (phase === 'starting' && event === 'started') return 'running'
  if (phase === 'starting' && event === 'failed') return 'gone'
  if (phase === 'running' && event === 'exit') return 'exited'
  return null
}

const HELD_OUTPUT = 1024 * 1024
const CLOSE_WAIT_MS = 3000

/** Ask the OS where the shell is, independently of its prompt or startup files. */
export async function shellDirectory(
  children: ChildRegistry,
  pid: number,
  platform: NodeJS.Platform,
): Promise<string | null> {
  if (!Number.isSafeInteger(pid) || pid <= 0) return null
  try {
    if (platform === 'linux') return await readlink(`/proc/${pid}/cwd`)
    if (platform !== 'darwin') return null
    const result = await run(
      children,
      'terminal.cwd',
      '/usr/sbin/lsof',
      ['-nP', '-a', '-p', String(pid), '-d', 'cwd', '-Fn0'],
      { cwd: '/', env: {}, timeoutMs: 2000, maxBytes: 65536 },
    )
    if (result.code !== 0 || result.cut) return null
    // The name field ends with NUL. Spaces and newlines belong to the path.
    const fields = result.stdout.split('\0')
    fields.pop() // Discard the final newline or a truncated field.
    const name = fields.map(field => field.trimStart()).find(field => field.startsWith('n/'))
    return name?.slice(1) ?? null
  } catch {
    // A vanished process or unavailable probe leaves the old directory intact.
    return null
  }
}

export type TerminalTarget =
  | { readonly kind: 'local' | 'device'; readonly signal: AbortSignal }
  | {
      readonly kind: 'ssh'
      readonly signal: AbortSignal
      readonly spec: ShellSpec
      readonly env: Record<string, string>
    }

interface Terminal {
  readonly id: string
  readonly windowId: number
  phase: Phase
  pid: number | null
  attached: boolean
  held: string
  heldExit: TerminalExit | null
  readonly started: (result: TerminalStart) => void
  readonly shell: string
  readonly cwd: string
  readonly ssh: boolean
  readonly release: () => void
  killed: boolean
}

export interface TerminalsDeps {
  readonly children: ChildRegistry
  readonly launch: LaunchHost
  readonly home: string
  /** The default project directory, where a terminal asked for no folder starts. */
  readonly projectDir?: () => string | null
  readonly shell: () => ShellSpec
  readonly env: () => Record<string, string>
  readonly output: (windowId: number, payload: TerminalOutput) => void
  readonly exited: (windowId: number, payload: TerminalExit) => void
  readonly log: Logger
}

export class Terminals {
  readonly #deps: TerminalsDeps
  readonly #terminals = new Map<string, Terminal>()
  readonly #killing = new Map<string, () => void>()
  #host: { readonly child: Child; readonly port: HostPort } | null = null

  constructor(deps: TerminalsDeps) {
    this.#deps = deps
  }

  /** Live terminals (not yet gone). */
  get size(): number {
    return this.#terminals.size
  }

  async start(
    windowId: number,
    request: { cwd?: string; cols: number; rows: number },
    target?: TerminalTarget,
  ): Promise<TerminalStart> {
    const ssh = target?.kind === 'ssh'
    // Never stat a remote directory on this machine or tell the user that ssh's own cwd
    // is the working directory of the remote shell.
    const cwd = target && target.kind !== 'local' ? this.#deps.home : await this.#cwd(request.cwd)
    if (target?.signal.aborted) return { ok: false, reason: 'The active gateway has changed.' }
    let host
    try {
      host = this.#ensureHost()
    } catch (error) {
      return { ok: false, reason: error instanceof Error ? error.message : String(error) }
    }
    const spec = ssh ? target.spec : this.#deps.shell()
    const id = randomUUID()
    return new Promise<TerminalStart>(resolve => {
      const disconnect = () => {
        const terminal = this.#terminals.get(id)
        if (!terminal) return
        if (terminal.phase === 'starting') return this.#end(terminal)
        // The SSH client can exit just ahead of its tunnel. Keep the exit pending for a
        // late attach, without replaying any buffered output from the retired host.
        if (terminal.phase === 'running') this.#move(terminal, 'exit')
        terminal.pid = null
        terminal.held = ''
        this.#kill(terminal)
        const exit = terminal.heldExit ?? { id, code: null, signal: 'disconnected' }
        if (terminal.attached) this.#finish(terminal, exit)
        else terminal.heldExit = exit
      }
      target?.signal.addEventListener('abort', disconnect, { once: true })
      this.#terminals.set(id, {
        id,
        windowId,
        phase: 'starting',
        pid: null,
        attached: false,
        held: '',
        heldExit: null,
        started: resolve,
        shell: spec.name,
        cwd: ssh ? (request.cwd ?? '~') : cwd,
        ssh,
        release: () => target?.signal.removeEventListener('abort', disconnect),
        killed: false,
      })
      host.port.post({
        type: 'start',
        id,
        file: spec.file,
        args: spec.args,
        cwd,
        env: ssh ? target.env : this.#deps.env(),
        cols: request.cols,
        rows: request.rows,
      })
    })
  }

  attach(windowId: number, id: string): void {
    const terminal = this.#owned(windowId, id)
    if (terminal === null || terminal.attached) return
    terminal.attached = true
    if (terminal.held !== '') this.#deps.output(windowId, { id, data: terminal.held })
    terminal.held = ''
    if (terminal.heldExit !== null) this.#finish(terminal, terminal.heldExit)
  }

  write(windowId: number, id: string, data: string): void {
    if (this.#owned(windowId, id)?.phase === 'running') this.#host?.port.post({ type: 'write', id, data })
  }

  resize(windowId: number, id: string, cols: number, rows: number): void {
    if (this.#owned(windowId, id)?.phase === 'running')
      this.#host?.port.post({ type: 'resize', id, cols, rows })
  }

  /** The shell's process id once it runs. */
  pid(windowId: number, id: string): number | null {
    return this.#owned(windowId, id)?.pid ?? null
  }

  /** A process can exit or lose its owner while the query is running. */
  async cwd(windowId: number, id: string): Promise<string | null> {
    if (this.#owned(windowId, id)?.ssh) return null
    const pid = this.pid(windowId, id)
    if (pid === null) return null
    const cwd = await shellDirectory(this.#deps.children, pid, process.platform)
    return this.pid(windowId, id) === pid ? cwd : null
  }

  dispose(windowId: number, id: string): void {
    const terminal = this.#owned(windowId, id)
    if (terminal !== null) this.#end(terminal)
  }

  forgetWindow(windowId: number): void {
    for (const terminal of this.#terminals.values()) if (terminal.windowId === windowId) this.#end(terminal)
  }

  /** Ends every terminal and waits (a bounded time) for the host to confirm each session is gone. */
  async close(): Promise<void> {
    for (const terminal of this.#terminals.values()) this.#end(terminal)
    const pending = [...this.#killing.keys()].map(
      id => new Promise<void>(resolve => this.#killing.set(id, resolve)),
    )
    let timer: ReturnType<typeof setTimeout> | undefined
    await Promise.race([
      Promise.all(pending),
      new Promise<void>(resolve => (timer = setTimeout(resolve, CLOSE_WAIT_MS))),
    ])
    clearTimeout(timer)
  }

  #owned(windowId: number, id: string): Terminal | null {
    const terminal = this.#terminals.get(id)
    return terminal !== undefined && terminal.windowId === windowId ? terminal : null
  }

  /**
   * Where a local shell starts, as main's safeTerminalCwd: the folder as the user named it (`~`
   * expanded, symlinks kept, so the prompt shows their path), a file's own folder, else home.
   */
  async #cwd(asked: string | undefined): Promise<string> {
    const requested = asked ?? this.#deps.projectDir?.() ?? undefined
    if (requested === undefined) return this.#deps.home
    const cwd = lexical(requested, this.#deps.home)
    try {
      return (await stat(cwd)).isDirectory() ? cwd : dirname(cwd)
    } catch {
      // Gone: the home folder, as a new terminal window would.
      return this.#deps.home
    }
  }

  #ensureHost(): { readonly child: Child; readonly port: HostPort } {
    if (this.#host !== null) return this.#host
    const host = this.#deps.launch(this.#deps.children)
    host.port.onMessage(message => this.#receive(message))
    void host.child.process.exited.then(code => {
      if (this.#host === host) this.#host = null
      return this.#hostGone(code)
    })
    this.#host = host
    return host
  }

  #receive(message: FromHost): void {
    if (message.type === 'killed') {
      this.#killing.get(message.id)?.()
      this.#killing.delete(message.id)
      return
    }
    const terminal = this.#terminals.get(message.id)
    if (terminal === undefined) return
    switch (message.type) {
      case 'started':
        if (this.#move(terminal, 'started')) {
          terminal.pid = message.pid
          terminal.started({ ok: true, id: terminal.id, shell: terminal.shell, cwd: terminal.cwd })
        }
        return
      case 'failed':
        if (this.#move(terminal, 'failed')) {
          terminal.release()
          this.#terminals.delete(terminal.id)
          const reason = terminal.ssh ? 'Could not start the SSH client.' : message.reason
          this.#deps.log.warn('terminal', 'shell did not start', { reason })
          terminal.started({ ok: false, reason })
        }
        return
      case 'data':
        if (terminal.phase !== 'running') return
        if (terminal.attached) this.#deps.output(terminal.windowId, { id: terminal.id, data: message.data })
        else terminal.held = (terminal.held + message.data).slice(-HELD_OUTPUT)
        return
      case 'exit':
        if (!this.#move(terminal, 'exit')) return
        if (terminal.attached)
          this.#finish(terminal, { id: terminal.id, code: message.code, signal: message.signal })
        else terminal.heldExit = { id: terminal.id, code: message.code, signal: message.signal }
        return
    }
  }

  #move(terminal: Terminal, event: TerminalEvent): boolean {
    const next = step(terminal.phase, event)
    if (next === null) return false
    terminal.phase = next
    return true
  }

  /** Reports the exit to the window, forgets the terminal, and ends what its shell left behind. */
  #finish(terminal: Terminal, exit: TerminalExit): void {
    this.#deps.exited(terminal.windowId, exit)
    this.#end(terminal)
  }

  /** Disposes: the host kills the session (also after the shell exited: its jobs may linger). */
  #end(terminal: Terminal): void {
    const was = terminal.phase
    if (!this.#move(terminal, 'dispose')) return
    terminal.release()
    this.#terminals.delete(terminal.id)
    if (was === 'starting') terminal.started({ ok: false, reason: 'The terminal was closed.' })
    this.#kill(terminal)
  }

  #kill(terminal: Terminal): void {
    if (this.#host === null || terminal.killed) return
    terminal.killed = true
    this.#killing.set(terminal.id, () => undefined)
    this.#host.port.post({ type: 'kill', id: terminal.id })
  }

  #hostGone(code: number | null): void {
    for (const resolve of this.#killing.values()) resolve()
    this.#killing.clear()
    for (const terminal of this.#terminals.values()) {
      if (terminal.phase === 'starting') {
        terminal.release()
        this.#terminals.delete(terminal.id)
        terminal.started({ ok: false, reason: 'The terminal host stopped.' })
      } else if (terminal.phase === 'running') {
        this.#move(terminal, 'exit')
        const exit = { id: terminal.id, code: null, signal: 'host-exited' }
        if (terminal.attached) this.#finish(terminal, exit)
        else terminal.heldExit = exit
      }
    }
    if (code !== 0) this.#deps.log.warn('terminal', 'terminal host exited', { code })
  }
}
