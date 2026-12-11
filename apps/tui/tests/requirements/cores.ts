/**
 * Terminal cores the requirement tests type into and read from: xterm.js headless (always),
 * Ghostty's core through `termctrl` (`HERMES_TERMCTRL`), WezTerm's mux server (`HERMES_WEZTERM`,
 * the `wezterm` binary; `wezterm-mux-server` beside it) and kitty under Xvfb (`HERMES_KITTY`, the
 * `kitty` binary; `Xvfb` on PATH). Each runs one command in a pty of a given size.
 *
 * xterm.js and Ghostty also hand over every byte the command wrote and how it ended; WezTerm and
 * kitty do not, so a stack on them puts a tap in front of the program (`fronts.ts`).
 */

import { existsSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { Unicode11Addon } from '@xterm/addon-unicode11'
import { Terminal as Xterm } from '@xterm/headless'

export type CoreName = 'xterm' | 'ghostty' | 'wezterm' | 'kitty'

export interface Exit {
  /** The exit status, or null when the process ended by a signal. */
  readonly code: number | null
  readonly signal: string | null
}

export interface Size {
  readonly cols: number
  readonly rows: number
}

/** What only some cores report: the command's own bytes and its end. */
export interface OwnRecord {
  raw(): Promise<Uint8Array>
  /** How the command ended, or null while it runs. */
  exit(): Promise<Exit | null>
}

/** A terminal running one command in a pty. */
export interface Outer {
  write(bytes: string): Promise<void>
  /** The visible rows as text, trailing blanks trimmed. */
  screen(): Promise<string[]>
  readonly record: OwnRecord | null
  close(): Promise<void>
}

type Env = Readonly<Record<string, string>>

/** `env -i` with exactly `env`, then the command: the environment a core's own spawn would not give. */
function clean(env: Env, argv: readonly string[]): string[] {
  return ['env', '-i', ...Object.entries(env).map(([k, v]) => `${k}=${v}`), ...argv]
}

async function run(
  argv: readonly string[],
  env: Readonly<Record<string, string | undefined>>,
  stdin = '',
): Promise<{ code: number; out: string }> {
  const proc = Bun.spawn([...argv], {
    env: { ...env },
    stdin: new TextEncoder().encode(stdin),
    stdout: 'pipe',
    stderr: 'pipe',
  })
  const [out, code] = await Promise.all([new Response(proc.stdout).text(), proc.exited])
  return { code, out }
}

function rowsOf(text: string, size: Size): string[] {
  const rows = text
    .replace(/\n$/, '')
    .split('\n')
    .map(row => row.trimEnd())
  return rows.slice(0, size.rows)
}

function binary(variable: string): string | null {
  const path = process.env[variable] ?? ''
  return path !== '' && existsSync(path) ? path : null
}

// ---- xterm.js ------------------------------------------------------------------------------------

class XtermOuter implements Outer, OwnRecord {
  private readonly term: Xterm
  private readonly proc: ReturnType<typeof Bun.spawn>
  private readonly chunks: Uint8Array[] = []
  readonly record = this

  constructor(argv: readonly string[], env: Env, size: Size) {
    this.term = new Xterm({ cols: size.cols, rows: size.rows, allowProposedApi: true, scrollback: 0 })
    this.term.loadAddon(new Unicode11Addon())
    this.term.unicode.activeVersion = '11'
    this.proc = Bun.spawn([...argv], {
      env: { ...env },
      terminal: {
        cols: size.cols,
        rows: size.rows,
        data: (_terminal: unknown, chunk: Uint8Array) => {
          this.chunks.push(chunk.slice())
          this.term.write(chunk)
        },
      },
    })
    this.term.onData(reply => this.proc.terminal?.write(reply))
  }

  write(bytes: string): Promise<void> {
    this.proc.terminal?.write(bytes)
    return Promise.resolve()
  }

  async screen(): Promise<string[]> {
    await new Promise<void>(resolve => this.term.write('', resolve))
    const buffer = this.term.buffer.active
    const rows: string[] = []
    for (let y = 0; y < this.term.rows; y++)
      rows.push((buffer.getLine(buffer.viewportY + y)?.translateToString(true) ?? '').trimEnd())
    return rows
  }

  raw(): Promise<Uint8Array> {
    return Promise.resolve(Buffer.concat(this.chunks))
  }

  exit(): Promise<Exit | null> {
    if (this.proc.exitCode !== null) return Promise.resolve({ code: this.proc.exitCode, signal: null })
    if (this.proc.signalCode !== null)
      return Promise.resolve({ code: null, signal: `${this.proc.signalCode}` })
    return Promise.resolve(null)
  }

  async close(): Promise<void> {
    if (this.proc.exitCode === null && this.proc.signalCode === null) this.proc.kill('SIGKILL')
    await this.proc.exited
    this.term.dispose()
  }
}

// ---- Ghostty's core through termctrl -------------------------------------------------------------

let sessions = 0

class GhosttyOuter implements Outer, OwnRecord {
  private readonly name = `req-${process.pid}-${++sessions}`
  private readonly runtime = mkdtempSync(join(tmpdir(), 'hermes-req-tc-'))
  readonly record = this

  private constructor(private readonly bin: string) {}

  static async open(bin: string, argv: readonly string[], env: Env, size: Size): Promise<GhosttyOuter> {
    const outer = new GhosttyOuter(bin)
    const started = await outer.ctl([
      'start',
      outer.name,
      '--cols',
      `${size.cols}`,
      '--rows',
      `${size.rows}`,
      '--',
      ...clean(env, argv),
    ])
    if (started.code !== 0) throw new Error(`termctrl start failed: ${started.out}`)
    return outer
  }

  private ctl(args: readonly string[], stdin = ''): Promise<{ code: number; out: string }> {
    return run([this.bin, ...args], { ...process.env, XDG_RUNTIME_DIR: this.runtime }, stdin)
  }

  async write(bytes: string): Promise<void> {
    await this.ctl(['send', this.name, '--stdin'], bytes)
  }

  async screen(): Promise<string[]> {
    return (await this.ctl(['show', this.name])).out
      .replace(/\n$/, '')
      .split('\n')
      .map(row => row.trimEnd())
  }

  async raw(): Promise<Uint8Array> {
    const proc = Bun.spawn([this.bin, 'logs', this.name, '--ansi'], {
      env: { ...process.env, XDG_RUNTIME_DIR: this.runtime },
      stdout: 'pipe',
    })
    const [bytes] = await Promise.all([new Response(proc.stdout).bytes(), proc.exited])
    return bytes
  }

  async exit(): Promise<Exit | null> {
    const status: unknown = JSON.parse((await this.ctl(['status', this.name, '--json'])).out)
    return parseStatus(status)
  }

  async close(): Promise<void> {
    await this.ctl(['stop', this.name])
    rmSync(this.runtime, { recursive: true, force: true })
  }
}

function field(value: unknown, key: string): unknown {
  return typeof value === 'object' && value !== null && key in value
    ? Object.getOwnPropertyDescriptor(value, key)?.value
    : undefined
}

/** `termctrl status --json`: `{state, exit: {code, signal}}`. */
function parseStatus(status: unknown): Exit | null {
  if (field(status, 'state') !== 'exited') return null
  const exit = field(status, 'exit')
  const code = field(exit, 'code')
  const signal = field(exit, 'signal')
  return { code: typeof code === 'number' ? code : null, signal: typeof signal === 'string' ? signal : null }
}

// ---- servers shared by every program of a test process ---------------------------------------------

/** WezTerm's mux server, Xvfb and kitty: started on first use, killed by `closeCores()`. */
const servers: { readonly kill: () => void }[] = []

/** Stop every server a core started (call from `afterAll`). */
export function closeCores(): void {
  for (const server of servers.splice(0)) server.kill()
  WeztermMux.reset()
  KittyServer.reset()
}

// ---- WezTerm's mux server (one per test process, a window per program) -----------------------------

class WeztermMux {
  private static shared: Promise<WeztermMux> | null = null
  readonly dir = mkdtempSync(join(tmpdir(), 'hermes-req-wez-'))
  readonly env: Env

  private constructor(readonly bin: string) {
    this.env = {
      PATH: process.env['PATH'] ?? '/usr/bin:/bin',
      HOME: this.dir,
      XDG_RUNTIME_DIR: this.dir,
      WEZTERM_CONFIG_FILE: join(this.dir, 'wezterm.lua'),
      WEZTERM_UNIX_SOCKET: join(this.dir, 'sock'),
    }
  }

  static get(bin: string, size: Size): Promise<WeztermMux> {
    WeztermMux.shared ??= WeztermMux.start(bin, size)
    return WeztermMux.shared
  }

  static reset(): void {
    WeztermMux.shared = null
  }

  private static async start(bin: string, size: Size): Promise<WeztermMux> {
    const mux = new WeztermMux(bin)
    writeFileSync(
      join(mux.dir, 'wezterm.lua'),
      [
        'return {',
        `  unix_domains = { { name = 'req', socket_path = '${join(mux.dir, 'sock')}' } },`,
        `  initial_cols = ${size.cols}, initial_rows = ${size.rows},`,
        "  exit_behavior = 'Hold',",
        "  default_prog = { 'sleep', '86400' },",
        '}',
      ].join('\n'),
    )
    const server = Bun.spawn([join(dirname(bin), 'wezterm-mux-server')], {
      env: { ...mux.env },
      stdout: 'ignore',
      stderr: 'ignore',
    })
    servers.push({ kill: () => server.kill('SIGKILL') })
    const until = Date.now() + 10_000
    while ((await mux.cli(['list'])).code !== 0) {
      if (Date.now() > until) throw new Error('wezterm-mux-server did not start')
      await Bun.sleep(50)
    }
    return mux
  }

  cli(args: readonly string[], stdin = ''): Promise<{ code: number; out: string }> {
    return run([this.bin, 'cli', '--no-auto-start', ...args], this.env, stdin)
  }
}

class WeztermOuter implements Outer {
  readonly record = null

  private constructor(
    private readonly mux: WeztermMux,
    private readonly pane: string,
    private readonly size: Size,
  ) {}

  static async open(bin: string, argv: readonly string[], env: Env, size: Size): Promise<WeztermOuter> {
    const mux = await WeztermMux.get(bin, size)
    const spawned = await mux.cli(['spawn', '--new-window', '--', ...clean(env, argv)])
    const pane = spawned.out.trim()
    if (spawned.code !== 0 || !/^\d+$/.test(pane)) throw new Error(`wezterm cli spawn failed: ${spawned.out}`)
    return new WeztermOuter(mux, pane, size)
  }

  async write(bytes: string): Promise<void> {
    await this.mux.cli(['send-text', '--pane-id', this.pane, '--no-paste'], bytes)
  }

  async screen(): Promise<string[]> {
    return rowsOf((await this.mux.cli(['get-text', '--pane-id', this.pane])).out, this.size)
  }

  async close(): Promise<void> {
    await this.mux.cli(['kill-pane', '--pane-id', this.pane])
  }
}

// ---- kitty under Xvfb (one per test process, an OS window per program) -----------------------------

class KittyServer {
  private static shared: Promise<KittyServer> | null = null
  readonly dir = mkdtempSync(join(tmpdir(), 'hermes-req-kitty-'))
  readonly socket = `unix:${join(this.dir, 'k')}`

  private constructor(readonly bin: string) {}

  static get(bin: string, size: Size): Promise<KittyServer> {
    KittyServer.shared ??= KittyServer.start(bin, size)
    return KittyServer.shared
  }

  static reset(): void {
    KittyServer.shared = null
  }

  /** An X server of our own on the first display from :99 with no lock file (xvfb-run's way). */
  private static async xvfb(): Promise<string> {
    let n = 99
    while (existsSync(`/tmp/.X${n}-lock`)) n++
    const xvfb = Bun.spawn(['Xvfb', `:${n}`, '-screen', '0', '1600x1000x24', '-nolisten', 'tcp'], {
      stdout: 'ignore',
      stderr: 'ignore',
    })
    servers.push({ kill: () => xvfb.kill('SIGKILL') })
    const until = Date.now() + 10_000
    // The lock file, not the socket file: where /tmp/.X11-unix is not 1777 (WSL) Xvfb listens on
    // the abstract socket only. kitty's own start-up wait covers the rest.
    while (!existsSync(`/tmp/.X${n}-lock`)) {
      if (Date.now() > until || xvfb.exitCode !== null) throw new Error('Xvfb did not start')
      await Bun.sleep(50)
    }
    return `:${n}`
  }

  private static async start(bin: string, size: Size): Promise<KittyServer> {
    const server = new KittyServer(bin)
    const env = {
      ...process.env,
      DISPLAY: await KittyServer.xvfb(),
      HOME: server.dir,
      XDG_CONFIG_HOME: server.dir,
      XDG_CACHE_HOME: server.dir,
      XDG_RUNTIME_DIR: server.dir,
    }
    const proc = Bun.spawn(
      [
        bin,
        '--config',
        'NONE',
        '-o',
        'allow_remote_control=yes',
        '--listen-on',
        server.socket,
        '-o',
        'remember_window_size=no',
        '-o',
        `initial_window_width=${size.cols}c`,
        '-o',
        `initial_window_height=${size.rows}c`,
        '-o',
        'linux_display_server=x11',
        '-o',
        'confirm_os_window_close=0',
        '--',
        'sleep',
        '86400',
      ],
      { env, stdout: 'ignore', stderr: 'ignore' },
    )
    servers.push({ kill: () => proc.kill('SIGKILL') })
    const until = Date.now() + 20_000
    while ((await server.at(['ls'])).code !== 0) {
      if (Date.now() > until) throw new Error('kitty did not start under Xvfb')
      await Bun.sleep(100)
    }
    return server
  }

  at(args: readonly string[], stdin = ''): Promise<{ code: number; out: string }> {
    const kitten = join(dirname(this.bin), 'kitten')
    return run([kitten, '@', '--to', this.socket, ...args], { ...process.env }, stdin)
  }
}

class KittyOuter implements Outer {
  readonly record = null

  private constructor(
    private readonly server: KittyServer,
    private readonly id: string,
    private readonly size: Size,
  ) {}

  static async open(bin: string, argv: readonly string[], env: Env, size: Size): Promise<KittyOuter> {
    const server = await KittyServer.get(bin, size)
    const launched = await server.at(['launch', '--type=os-window', '--', ...clean(env, argv)])
    const id = launched.out.trim()
    if (launched.code !== 0 || !/^\d+$/.test(id)) throw new Error(`kitty launch failed: ${launched.out}`)
    return new KittyOuter(server, id, size)
  }

  async write(bytes: string): Promise<void> {
    await this.server.at(['send-text', '--match', `id:${this.id}`, '--stdin'], bytes)
  }

  async screen(): Promise<string[]> {
    return rowsOf((await this.server.at(['get-text', '--match', `id:${this.id}`])).out, this.size)
  }

  async close(): Promise<void> {
    await this.server.at(['close-window', '--match', `id:${this.id}`])
  }
}

// ---- choosing ------------------------------------------------------------------------------------

const VARIABLES: Readonly<Record<Exclude<CoreName, 'xterm'>, string>> = {
  ghostty: 'HERMES_TERMCTRL',
  wezterm: 'HERMES_WEZTERM',
  kitty: 'HERMES_KITTY',
}

/** The cores this host can run, in the order the matrix lists them. */
export function availableCores(): CoreName[] {
  const cores: CoreName[] = ['xterm']
  if (binary(VARIABLES.ghostty) !== null) cores.push('ghostty')
  if (binary(VARIABLES.wezterm) !== null) cores.push('wezterm')
  if (binary(VARIABLES.kitty) !== null && Bun.which('Xvfb') !== null) cores.push('kitty')
  return cores
}

export async function openCore(
  core: CoreName,
  argv: readonly string[],
  env: Env,
  size: Size,
): Promise<Outer> {
  if (core === 'xterm') return new XtermOuter(argv, env, size)
  const bin = binary(VARIABLES[core])
  if (bin === null) throw new Error(`${VARIABLES[core]} does not name a binary`)
  switch (core) {
    case 'ghostty':
      return GhosttyOuter.open(bin, argv, env, size)
    case 'wezterm':
      return WeztermOuter.open(bin, argv, env, size)
    case 'kitty':
      return KittyOuter.open(bin, argv, env, size)
    default: {
      const unknown: never = core
      return unknown
    }
  }
}
