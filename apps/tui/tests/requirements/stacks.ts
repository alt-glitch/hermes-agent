/**
 * Where the requirement tests run the shipped terminal UI: a terminal core (`cores.ts`), alone or
 * with a multiplexer in front of it (`fronts.ts`). A test types bytes into the terminal as a
 * person's keyboard would, reads the screen the terminal drew, and reads the bytes the UI itself
 * wrote and how it ended (through the front: under a multiplexer the terminal only sees its redraw).
 *
 * The UI is the built bundle, `dist/hermes-terminal.js`, started as the launcher starts it
 * (`node --experimental-ffi --no-warnings <bundle>`, `src/hermes/cli/commands/tui`) with a clean
 * environment: `PATH`, `TERM`, `LANG`, a fresh `HERMES_HOME`, what the row sets, and
 * `HERMES_TUI_BACKEND` naming the stand-in backend (`backend.ts`), which reports what the UI sent.
 */

import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { availableCores, openCore, type CoreName, type Exit, type Outer, type Size } from './cores'
import { Direct, Tap, Tmux, Zellij, zellijBinary, type Front, type MuxName } from './fronts'

export interface Stack {
  readonly core: CoreName
  readonly mux: MuxName | null
  readonly name: string
}

const SIZE: Size = { cols: 100, rows: 16 }

/** The bundle under test; `just tui requirements` builds it first. */
export const BUNDLE = join(import.meta.dir, '..', '..', 'dist', 'hermes-terminal.js')
const BACKEND = join(import.meta.dir, 'backend.ts')

/** What the key rows type after a row's input, then Enter: the draft comes back with it as the send. */
const MARK = '·END'

function binary(name: string): string {
  const found = Bun.which(name)
  if (found === null) throw new Error(`${name} is not on PATH`)
  return found
}

function uiArgv(): string[] {
  if (!existsSync(BUNDLE)) throw new Error(`${BUNDLE} is missing: run \`just tui build\``)
  return [binary('node'), '--experimental-ffi', '--no-warnings', BUNDLE]
}

function frontFor(stack: Stack, outerRecords: boolean): Front {
  switch (stack.mux) {
    case null:
      return outerRecords ? new Direct() : new Tap()
    case 'tmux':
      return new Tmux()
    case 'zellij': {
      const bin = zellijBinary()
      if (bin === null) throw new Error('HERMES_ZELLIJ does not name a binary')
      return new Zellij(bin)
    }
    default: {
      const unknown: never = stack.mux
      return unknown
    }
  }
}

/** The composer as drawn: the last row starting `❯`, and the indented rows under it, `❯ ` cut. */
export function composerOf(rows: readonly string[]): string | null {
  let top = -1
  for (let y = rows.length - 1; y >= 0 && top < 0; y--) if ((rows[y] ?? '').startsWith('❯')) top = y
  if (top < 0) return null
  const lines = [(rows[top] ?? '').slice(1).trim()]
  for (let y = top + 1; y < rows.length; y++) {
    const row = rows[y] ?? ''
    if (!/^ {2}\S/.test(row)) break
    lines.push(row.trim())
  }
  return lines.join('\n')
}

// ---- the UI running in a stack -------------------------------------------------------------------

export class UiRun {
  private constructor(
    private readonly outer: Outer,
    private readonly front: Front,
    private readonly dir: string,
    readonly pid: number,
  ) {}

  private get record(): string {
    return join(this.dir, 'sent')
  }

  static async start(stack: Stack, env: Readonly<Record<string, string>> = {}): Promise<UiRun> {
    const dir = mkdtempSync(join(tmpdir(), 'hermes-req-ui-'))
    // A UTF-8 locale, as a person's shell has: without one tmux draws every non-ASCII cell as `_`.
    const base = {
      PATH: process.env['PATH'] ?? '/usr/bin:/bin',
      TERM: 'xterm-256color',
      LANG: 'C.UTF-8',
      HERMES_HOME: join(dir, 'home'),
      HERMES_TUI_BACKEND: JSON.stringify([process.execPath, '--no-install', BACKEND]),
      REQ_RECORD: join(dir, 'sent'),
      ...env,
    }
    const front = frontFor(stack, stack.core === 'xterm' || stack.core === 'ghostty')
    let outer: Outer | null = null
    try {
      outer = await openCore(stack.core, front.argv(uiArgv()), base, SIZE)
      await front.release(outer)
      const pid = await waitReady(outer, dir)
      // Let the first frames settle and the terminal's replies arrive before a test types.
      await Bun.sleep(200)
      return new UiRun(outer, front, dir, pid)
    } catch (error) {
      // What the UI wrote last and how it ended, to tell a slow start from a crash.
      const said = outer === null ? '' : await front.output(outer).catch(() => '')
      const ended = outer === null ? null : await front.exit(outer).catch(() => null)
      await front.close()
      await outer?.close()
      rmSync(dir, { recursive: true, force: true })
      if (!(error instanceof Error)) throw error
      throw new Error(
        `${error.message}\nexit: ${JSON.stringify(ended)}\nlast output: ${JSON.stringify(said.slice(-600))}`,
        { cause: error },
      )
    }
  }

  /** Type bytes; a number waits that many milliseconds. Then give the UI time to draw. */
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

  /** The composer's draft as drawn (after `❯ `), or null when no composer is on screen. */
  async composer(): Promise<string | null> {
    return composerOf(await settled(this.outer))
  }

  /** Every text the UI sent with `turn.send`, in order. */
  sent(): string[] {
    if (!existsSync(this.record)) return []
    return readFileSync(this.record, 'utf8')
      .split('\n')
      .filter(line => line !== '')
      .map(line => {
        const text: unknown = JSON.parse(line)
        return typeof text === 'string' ? text : ''
      })
  }

  /**
   * Submit the draft with a mark typed after it, and return every send, the last without its mark:
   * the draft the UI held, code point for code point, whatever the terminal drew. Null when the
   * mark never came back.
   */
  async submit(): Promise<string[] | null> {
    const before = this.sent().length
    await this.type(MARK, '\r')
    const until = Date.now() + 3000
    for (;;) {
      const sent = this.sent()
      const last = sent.at(-1)
      if (sent.length > before && last !== undefined && last.endsWith(MARK))
        return [...sent.slice(0, -1), last.slice(0, -MARK.length)]
      if (Date.now() > until) return null
      await Bun.sleep(30)
    }
  }

  /** Every byte the UI wrote, as text (latin1: one char per byte, so escapes match exactly). */
  output(): Promise<string> {
    return this.front.output(this.outer)
  }

  /**
   * What reached the terminal itself (under a multiplexer, the multiplexer's redraw, not the UI's
   * bytes); null where the core records nothing.
   */
  async terminalOutput(): Promise<string | null> {
    const record = this.outer.record
    return record === null ? null : Buffer.from(await record.raw()).toString('latin1')
  }

  signal(name: NodeJS.Signals): void {
    process.kill(this.pid, name)
  }

  /** Wait for the UI to end; null when it is still running after `ms`. */
  async exited(ms = 3000): Promise<Exit | null> {
    const until = Date.now() + ms
    for (;;) {
      const exit = await this.front.exit(this.outer)
      if (exit !== null || Date.now() > until) return exit
      await Bun.sleep(30)
    }
  }

  async close(): Promise<void> {
    await this.front.close()
    await this.outer.close()
    rmSync(this.dir, { recursive: true, force: true })
  }
}

/**
 * The screen once it stops changing and shows the composer: a multiplexer (Zellij) repaints on its
 * own schedule, and a read in the middle of that sees half a screen.
 */
async function settled(outer: Outer): Promise<string[]> {
  const until = Date.now() + 3000
  let last = await outer.screen()
  for (;;) {
    await Bun.sleep(60)
    const now = await outer.screen()
    const whole = composerOf(now) !== null
    if ((whole && now.join('\n') === last.join('\n')) || Date.now() > until) return now
    last = now
  }
}

/** Ready: the backend said hello (it wrote the UI's pid) and the reply and the composer are drawn. */
async function waitReady(outer: Outer, dir: string): Promise<number> {
  const pidFile = join(dir, 'sent.pid')
  const until = Date.now() + 20_000
  for (;;) {
    const rows = await outer.screen()
    if (existsSync(pidFile) && rows.some(r => r.includes('AFTER-CSI')) && composerOf(rows) !== null)
      return Number(readFileSync(pidFile, 'utf8').trim())
    if (Date.now() > until) throw new Error(`the UI never drew its first reply:\n${rows.join('\n')}`)
    await Bun.sleep(30)
  }
}

/** Run `body` against a fresh UI, closing it however the body ends. */
export async function withUi<T>(
  stack: Stack,
  env: Readonly<Record<string, string>>,
  body: (ui: UiRun) => Promise<T>,
): Promise<T> {
  const ui = await UiRun.start(stack, env)
  try {
    return await body(ui)
  } finally {
    await ui.close()
  }
}

/**
 * The stacks this host can run: each core `cores.ts` finds, alone, under tmux when it is installed,
 * and under Zellij with `HERMES_ZELLIJ`. `HERMES_REQ_STACKS` (comma-separated names) narrows them.
 */
export function stacks(): Stack[] {
  const muxes: MuxName[] = []
  if (Bun.which('tmux') !== null) muxes.push('tmux')
  if (zellijBinary() !== null) muxes.push('zellij')
  const all: Stack[] = []
  for (const core of availableCores()) {
    all.push({ core, mux: null, name: core })
    for (const mux of muxes) all.push({ core, mux, name: `${core}+${mux}` })
  }
  const only = (process.env['HERMES_REQ_STACKS'] ?? '').split(',').filter(s => s !== '')
  return only.length === 0 ? all : all.filter(s => only.includes(s.name))
}
