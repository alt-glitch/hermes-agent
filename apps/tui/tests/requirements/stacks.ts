/**
 * Where the requirement tests run the probe: a terminal core (xterm.js headless, Ghostty's core
 * through `termctrl`), alone or with tmux in front of the probe. A test types bytes into the
 * terminal as a person's keyboard would, reads the screen the terminal drew, and reads the bytes
 * the probe itself wrote (from the pty when alone, through `tmux pipe-pane` under tmux, where the
 * terminal only sees tmux's redraw).
 *
 * The probe runs with a clean environment: `PATH`, `TERM`, `LANG` and what the row sets.
 */

import { mkdtempSync, existsSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Unicode11Addon } from '@xterm/addon-unicode11'
import { Terminal as Xterm } from '@xterm/headless'

export interface Exit {
  /** The exit status, or null when the process ended by a signal. */
  readonly code: number | null
  readonly signal: string | null
}

/** A terminal running one command in a pty. */
interface Outer {
  write(bytes: string): Promise<void>
  /** The visible rows as text, trailing blanks trimmed. */
  screen(): Promise<string[]>
  /** Every byte the command wrote to the terminal. */
  raw(): Promise<Uint8Array>
  /** How the command ended, or null while it runs. */
  exit(): Promise<Exit | null>
  close(): Promise<void>
}

export type CoreName = 'xterm' | 'ghostty'

export interface Stack {
  readonly core: CoreName
  readonly tmux: boolean
  readonly name: string
}

interface Size {
  readonly cols: number
  readonly rows: number
}

const SIZE: Size = { cols: 100, rows: 12 }

// ---- the probe, bundled once for Node (the runtime the UI ships on) --------------------------------

let bundled: Promise<string> | null = null

function probeScript(): Promise<string> {
  bundled ??= (async () => {
    const dir = mkdtempSync(join(tmpdir(), 'hermes-req-probe-'))
    const result = await Bun.build({
      entrypoints: [join(import.meta.dir, 'probe.ts')],
      outdir: dir,
      target: 'node',
      format: 'esm',
      naming: 'probe.mjs',
    })
    if (!result.success) throw new Error(`probe build failed: ${result.logs.map(String).join('\n')}`)
    return join(dir, 'probe.mjs')
  })()
  return bundled
}

function nodeBinary(): string {
  const found = Bun.which('node')
  if (found === null) throw new Error('node is not on PATH')
  return found
}

// ---- xterm.js ------------------------------------------------------------------------------------

class XtermOuter implements Outer {
  private readonly term: Xterm
  private readonly proc: ReturnType<typeof Bun.spawn>
  private readonly chunks: Uint8Array[] = []

  constructor(argv: readonly string[], env: Readonly<Record<string, string>>, size: Size) {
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

/** `HERMES_TERMCTRL` names the `termctrl` binary; the Ghostty rows are skipped without it. */
export function termctrlBinary(): string | null {
  const path = process.env['HERMES_TERMCTRL'] ?? ''
  return path !== '' && existsSync(path) ? path : null
}

let sessions = 0

class GhosttyOuter implements Outer {
  private readonly name = `req-${process.pid}-${++sessions}`
  private readonly runtime = mkdtempSync(join(tmpdir(), 'hermes-req-tc-'))

  private constructor(private readonly bin: string) {}

  static async open(
    bin: string,
    argv: readonly string[],
    env: Readonly<Record<string, string>>,
    size: Size,
  ): Promise<GhosttyOuter> {
    const outer = new GhosttyOuter(bin)
    const assignments = Object.entries(env).map(([k, v]) => `${k}=${v}`)
    await outer.run(
      ['start', outer.name, '--cols', `${size.cols}`, '--rows', `${size.rows}`],
      ['--', 'env', '-i', ...assignments, ...argv],
    )
    return outer
  }

  private async run(args: readonly string[], tail: readonly string[] = [], stdin = ''): Promise<string> {
    const proc = Bun.spawn([this.bin, ...args, ...tail], {
      env: { ...process.env, XDG_RUNTIME_DIR: this.runtime },
      stdin: new TextEncoder().encode(stdin),
      stdout: 'pipe',
      stderr: 'pipe',
    })
    const [out] = await Promise.all([new Response(proc.stdout).text(), proc.exited])
    return out
  }

  async write(bytes: string): Promise<void> {
    await this.run(['send', this.name, '--stdin'], [], bytes)
  }

  async screen(): Promise<string[]> {
    const text = await this.run(['show', this.name])
    return text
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
    const status: unknown = JSON.parse(await this.run(['status', this.name, '--json']))
    return parseStatus(status)
  }

  async close(): Promise<void> {
    await this.run(['stop', this.name])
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

// ---- tmux in front of the probe ------------------------------------------------------------------

const TMUX_CONF = [
  'set -g status off',
  'set -g remain-on-exit on',
  'set -g default-terminal tmux-256color',
  // tmux 3.5's default; 3.4's 500 ms would join a lone Esc and the next key into Alt+key.
  'set -s escape-time 10',
  // Hand the pane extended keys (CSI u) as the outer terminal reports them; with tmux 3.4's
  // default (off) a CSI-u Shift+letter from the outer terminal is dropped before the pane sees it.
  'set -s extended-keys always',
].join('\n')

class Tmux {
  readonly dir = mkdtempSync(join(tmpdir(), 'hermes-req-tmux-'))
  readonly socket = join(this.dir, 's')
  readonly piped = join(this.dir, 'out')
  readonly go = join(this.dir, 'go')

  /** The command the outer terminal runs: tmux, whose one pane waits for `go`, then runs the probe. */
  argv(probe: readonly string[]): string[] {
    writeFileSync(join(this.dir, 'conf'), `${TMUX_CONF}\n`)
    const quoted = probe.map(a => `'${a.replace(/'/g, `'\\''`)}'`).join(' ')
    const pane = `while [ ! -e '${this.go}' ]; do sleep 0.02; done; exec ${quoted}`
    return ['tmux', '-S', this.socket, '-f', join(this.dir, 'conf'), 'new-session', '-s', 'probe', pane]
  }

  async ctl(...args: string[]): Promise<{ ok: boolean; out: string }> {
    const proc = Bun.spawn(['tmux', '-S', this.socket, ...args], { stdout: 'pipe', stderr: 'pipe' })
    const [out, code] = await Promise.all([new Response(proc.stdout).text(), proc.exited])
    return { ok: code === 0, out }
  }

  /** Once the session is up: pipe the pane's output to a file, then let the probe start. */
  async release(): Promise<void> {
    const until = Date.now() + 10_000
    while (!(await this.ctl('has-session', '-t', 'probe')).ok) {
      if (Date.now() > until) throw new Error('tmux session did not start')
      await Bun.sleep(20)
    }
    const piped = await this.ctl('pipe-pane', '-o', '-t', 'probe', `cat >> '${this.piped}'`)
    if (!piped.ok) throw new Error(`tmux pipe-pane failed: ${piped.out}`)
    writeFileSync(this.go, '')
  }

  async exit(): Promise<Exit | null> {
    const { out } = await this.ctl(
      'display',
      '-p',
      '-t',
      'probe',
      '#{pane_dead}|#{pane_dead_status}|#{pane_dead_signal}',
    )
    const [dead, status, signal] = out.trim().split('|')
    if (dead !== '1') return null
    return {
      code: status === undefined || status === '' ? null : Number(status),
      signal: signal === undefined || signal === '' ? null : signal,
    }
  }

  async close(): Promise<void> {
    await this.ctl('kill-server')
    rmSync(this.dir, { recursive: true, force: true })
  }
}

// ---- a probe running in a stack ------------------------------------------------------------------

export class ProbeRun {
  private constructor(
    private readonly outer: Outer,
    private readonly tmux: Tmux | null,
    readonly pid: number,
  ) {}

  static async start(
    stack: Stack,
    env: Readonly<Record<string, string>> = {},
    size = SIZE,
  ): Promise<ProbeRun> {
    const probe = [nodeBinary(), await probeScript()]
    // A UTF-8 locale, as a person's shell has: without one tmux draws every non-ASCII cell as `_`.
    const base = {
      PATH: process.env['PATH'] ?? '/usr/bin:/bin',
      TERM: 'xterm-256color',
      LANG: 'C.UTF-8',
      ...env,
    }
    const tmux = stack.tmux ? new Tmux() : null
    const argv = tmux === null ? probe : tmux.argv(probe)
    const bin = termctrlBinary()
    let outer: Outer
    if (stack.core === 'xterm') outer = new XtermOuter(argv, base, size)
    else if (bin === null) throw new Error('HERMES_TERMCTRL is not set')
    else outer = await GhosttyOuter.open(bin, argv, base, size)
    try {
      await tmux?.release()
      const pid = await waitReady(outer)
      // Let the first frame settle and the terminal's replies arrive before a test types.
      await Bun.sleep(150)
      return new ProbeRun(outer, tmux, pid)
    } catch (error) {
      await outer.close()
      await tmux?.close()
      throw error
    }
  }

  /** Type bytes; a number waits that many milliseconds. Then give the probe time to draw. */
  async type(...chunks: readonly (string | number)[]): Promise<void> {
    for (const chunk of chunks) {
      if (typeof chunk === 'number') await Bun.sleep(chunk)
      else {
        await this.outer.write(chunk)
        await Bun.sleep(60)
      }
    }
    await Bun.sleep(250)
  }

  screen(): Promise<string[]> {
    return this.outer.screen()
  }

  /** The composer's draft as drawn (after `❯ `), or null when no composer row is on screen. */
  async composer(): Promise<string | null> {
    const rows = await this.screen()
    for (let y = rows.length - 1; y >= 0; y--) {
      const row = rows[y] ?? ''
      if (row.startsWith('❯')) return row.slice(1).trim()
    }
    return null
  }

  /** The draft as the probe holds it, read from its row of code points (null: no such row). */
  async draft(): Promise<string | null> {
    const row = (await this.screen()).find(r => r.startsWith('codes:'))
    if (row === undefined) return null
    const codes = row.slice('codes:'.length).trim()
    return codes === '' ? '' : String.fromCodePoint(...codes.split(' ').map(h => Number.parseInt(h, 16)))
  }

  /** Every byte the probe wrote, as text (latin1: one char per byte, so escapes match exactly). */
  async output(): Promise<string> {
    if (this.tmux === null) return Buffer.from(await this.outer.raw()).toString('latin1')
    // pipe-pane writes through `cat`: give it a moment to flush what the probe wrote last.
    await Bun.sleep(100)
    return existsSync(this.tmux.piped) ? readFileSync(this.tmux.piped).toString('latin1') : ''
  }

  signal(name: NodeJS.Signals): void {
    process.kill(this.pid, name)
  }

  /** Wait for the probe to end; null when it is still running after `ms`. */
  async exited(ms = 3000): Promise<Exit | null> {
    const until = Date.now() + ms
    for (;;) {
      const exit = this.tmux === null ? await this.outer.exit() : await this.tmux.exit()
      if (exit !== null || Date.now() > until) return exit
      await Bun.sleep(30)
    }
  }

  async close(): Promise<void> {
    await this.tmux?.close()
    await this.outer.close()
  }
}

async function waitReady(outer: Outer): Promise<number> {
  const until = Date.now() + 10_000
  for (;;) {
    const rows = await outer.screen()
    const match = rows.map(row => /REQ-PROBE READY pid=(\d+)/.exec(row)).find(m => m !== null)
    if (match !== undefined && match !== null) return Number(match[1])
    if (Date.now() > until) throw new Error(`probe never drew its first frame:\n${rows.join('\n')}`)
    await Bun.sleep(30)
  }
}

/** Run `body` against a fresh probe, closing it however the body ends. */
export async function withProbe<T>(
  stack: Stack,
  env: Readonly<Record<string, string>>,
  body: (probe: ProbeRun) => Promise<T>,
): Promise<T> {
  const probe = await ProbeRun.start(stack, env)
  try {
    return await body(probe)
  } finally {
    await probe.close()
  }
}

/**
 * The stacks this host can run: xterm.js always; Ghostty with `HERMES_TERMCTRL`; each again with
 * tmux in front when tmux is installed. `HERMES_REQ_STACKS` (comma-separated names) narrows them.
 */
export function stacks(): Stack[] {
  const cores: CoreName[] = termctrlBinary() === null ? ['xterm'] : ['xterm', 'ghostty']
  const all: Stack[] = []
  for (const core of cores) {
    all.push({ core, tmux: false, name: core })
    if (Bun.which('tmux') !== null) all.push({ core, tmux: true, name: `${core}+tmux` })
  }
  const only = (process.env['HERMES_REQ_STACKS'] ?? '').split(',').filter(s => s !== '')
  return only.length === 0 ? all : all.filter(s => only.includes(s.name))
}
