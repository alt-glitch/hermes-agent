/**
 * Where the requirement tests run the probe: a terminal core (`cores.ts`), alone or with a
 * multiplexer in front of the probe (`fronts.ts`). A test types bytes into the terminal as a
 * person's keyboard would, reads the screen the terminal drew, and reads the bytes the probe itself
 * wrote and how it ended (through the front: under a multiplexer the terminal only sees its redraw).
 *
 * The probe runs with a clean environment: `PATH`, `TERM`, `LANG` and what the row sets.
 */

import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { availableCores, openCore, type CoreName, type Exit, type Outer, type Size } from './cores'
import { Direct, Tap, Tmux, Zellij, zellijBinary, type Front, type MuxName } from './fronts'

export interface Stack {
  readonly core: CoreName
  readonly mux: MuxName | null
  readonly name: string
}

const SIZE: Size = { cols: 100, rows: 12 }

// ---- the probe, bundled once for Node (the runtime the UI ships on) ------------------------------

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

// ---- a probe running in a stack ------------------------------------------------------------------

export class ProbeRun {
  private constructor(
    private readonly outer: Outer,
    private readonly front: Front,
    readonly pid: number,
  ) {}

  static async start(stack: Stack, env: Readonly<Record<string, string>> = {}): Promise<ProbeRun> {
    const probe = [nodeBinary(), await probeScript()]
    // A UTF-8 locale, as a person's shell has: without one tmux draws every non-ASCII cell as `_`.
    const base = {
      PATH: process.env['PATH'] ?? '/usr/bin:/bin',
      TERM: 'xterm-256color',
      LANG: 'C.UTF-8',
      ...env,
    }
    const front = frontFor(stack, stack.core === 'xterm' || stack.core === 'ghostty')
    let outer: Outer | null = null
    try {
      outer = await openCore(stack.core, front.argv(probe), base, SIZE)
      await front.release(outer)
      const pid = await waitReady(outer)
      // Let the first frame settle and the terminal's replies arrive before a test types.
      await Bun.sleep(150)
      return new ProbeRun(outer, front, pid)
    } catch (error) {
      await front.close()
      await outer?.close()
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

  /**
   * The screen once it stops changing and shows the probe's rows: a multiplexer (Zellij) repaints
   * on its own schedule, and a read in the middle of that sees half a screen.
   */
  private async settled(): Promise<string[]> {
    const until = Date.now() + 3000
    let last = await this.screen()
    for (;;) {
      await Bun.sleep(60)
      const now = await this.screen()
      const whole = now.some(r => r.startsWith('codes:')) && now.some(r => r.startsWith('❯'))
      if ((whole && now.join('\n') === last.join('\n')) || Date.now() > until) return now
      last = now
    }
  }

  /** The composer's draft as drawn (after `❯ `), or null when no composer row is on screen. */
  async composer(): Promise<string | null> {
    const rows = await this.settled()
    for (let y = rows.length - 1; y >= 0; y--) {
      const row = rows[y] ?? ''
      if (row.startsWith('❯')) return row.slice(1).trim()
    }
    return null
  }

  /** The draft as the probe holds it, read from its row of code points (null: no such row). */
  async draft(): Promise<string | null> {
    const row = (await this.settled()).find(r => r.startsWith('codes:'))
    if (row === undefined) return null
    const codes = row.slice('codes:'.length).trim()
    return codes === '' ? '' : String.fromCodePoint(...codes.split(' ').map(h => Number.parseInt(h, 16)))
  }

  /** Every byte the probe wrote, as text (latin1: one char per byte, so escapes match exactly). */
  output(): Promise<string> {
    return this.front.output(this.outer)
  }

  signal(name: NodeJS.Signals): void {
    process.kill(this.pid, name)
  }

  /** Wait for the probe to end; null when it is still running after `ms`. */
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
  }
}

async function waitReady(outer: Outer): Promise<number> {
  const until = Date.now() + 15_000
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
