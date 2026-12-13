/**
 * What stands between a terminal core and the program, and how a test gets the program's own bytes and
 * exit status through it:
 * - nothing (the core records them: xterm.js, Ghostty);
 * - a tap: `script` gives the program a pty of its own and keeps its output and exit status in files
 *   (cores that do not record: WezTerm, kitty);
 * - tmux, whose pane output `pipe-pane` copies and whose dead pane keeps the status;
 * - Zellij in locked mode (every key goes to the pane), its one pane running the program in a tap.
 */

import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import type { Exit, Outer } from './cores'

export type MuxName = 'tmux' | 'zellij'

export interface Front {
  /** The command the core runs, given the program's. */
  argv(program: readonly string[]): string[]
  /** Once the core runs it: anything that must happen before the program starts. */
  release(outer: Outer): Promise<void>
  /** Every byte the program wrote, one char per byte (latin1), so escapes match exactly. */
  output(outer: Outer): Promise<string>
  exit(outer: Outer): Promise<Exit | null>
  close(): Promise<void>
}

const quote = (arg: string): string => `'${arg.replace(/'/g, `'\\''`)}'`

async function ctl(argv: readonly string[]): Promise<{ ok: boolean; out: string }> {
  const proc = Bun.spawn([...argv], { stdout: 'pipe', stderr: 'pipe' })
  const [out, code] = await Promise.all([new Response(proc.stdout).text(), proc.exited])
  return { ok: code === 0, out }
}

/** The core itself records what the program wrote and how it ended. */
export class Direct implements Front {
  argv(program: readonly string[]): string[] {
    return [...program]
  }

  release(): Promise<void> {
    return Promise.resolve()
  }

  async output(outer: Outer): Promise<string> {
    if (outer.record === null) throw new Error('this core records nothing: use a tap')
    return Buffer.from(await outer.record.raw()).toString('latin1')
  }

  exit(outer: Outer): Promise<Exit | null> {
    if (outer.record === null) throw new Error('this core records nothing: use a tap')
    return outer.record.exit()
  }

  close(): Promise<void> {
    return Promise.resolve()
  }
}

/**
 * `script` between the terminal and the program, its log and the program's status kept in files.
 * Both process groups (the shell running `script`, and the program, which `script` makes a session
 * leader on its own pty) record their ids, so `close` ends them even when the core's pane outlives
 * neither: a WezTerm or kitty pane closed or killed leaves `script` and the program running.
 */
export class Tap implements Front {
  readonly dir = mkdtempSync(join(tmpdir(), 'hermes-req-tap-'))
  private readonly log = join(this.dir, 'log')
  private readonly status = join(this.dir, 'status')
  private readonly groups = [join(this.dir, 'outer.pid'), join(this.dir, 'program.pid')] as const

  /** `settle`: seconds to wait first, for a pane whose size its multiplexer has not set yet. */
  constructor(private readonly settle = 0) {}

  argv(program: readonly string[]): string[] {
    const [outer, inner] = this.groups
    const command = `echo $$ > ${quote(inner)}; exec ${program.map(quote).join(' ')}`
    const body = `echo $$ > "$3"; sleep ${this.settle}; SHELL=/bin/sh script -qfec "$0" "$1"; echo $? > "$2.tmp"; mv "$2.tmp" "$2"`
    return ['sh', '-c', body, command, this.log, this.status, outer]
  }

  release(): Promise<void> {
    return Promise.resolve()
  }

  output(): Promise<string> {
    if (!existsSync(this.log)) return Promise.resolve('')
    // `script` adds a line before the output and one after; neither has an escape in it.
    const text = readFileSync(this.log).toString('latin1')
    const start = text.indexOf('\n') + 1
    const end = text.lastIndexOf('\nScript done')
    return Promise.resolve(text.slice(start, end < start ? text.length : end))
  }

  exit(): Promise<Exit | null> {
    if (!existsSync(this.status)) return Promise.resolve(null)
    return Promise.resolve({ code: Number(readFileSync(this.status, 'utf8').trim()), signal: null })
  }

  close(): Promise<void> {
    for (const file of this.groups) {
      if (!existsSync(file)) continue
      const pid = Number(readFileSync(file, 'utf8').trim())
      if (!Number.isInteger(pid) || pid <= 1) continue
      // The group first (the program's helpers share it), then the process in case it leads none.
      for (const target of [-pid, pid]) {
        try {
          process.kill(target, 'SIGKILL')
        } catch (error) {
          // ESRCH: it has already ended, which is the outcome close wants.
          if ((error as NodeJS.ErrnoException).code !== 'ESRCH') throw error
        }
      }
    }
    rmSync(this.dir, { recursive: true, force: true })
    return Promise.resolve()
  }
}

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

/**
 * tmux in front of the program; its pane waits for `go` so `pipe-pane` misses no byte, and keeps the
 * program's status in a file (tmux 3.4's `pane_dead_status` is sometimes empty for a pane that
 * exited 0).
 */
export class Tmux implements Front {
  readonly dir = mkdtempSync(join(tmpdir(), 'hermes-req-tmux-'))
  private readonly socket = join(this.dir, 's')
  private readonly piped = join(this.dir, 'out')
  private readonly go = join(this.dir, 'go')
  private readonly status = join(this.dir, 'status')

  argv(program: readonly string[]): string[] {
    writeFileSync(join(this.dir, 'conf'), `${TMUX_CONF}\n`)
    const status = quote(this.status)
    const pane = `while [ ! -e ${quote(this.go)} ]; do sleep 0.02; done; ${program.map(quote).join(' ')}; echo $? > ${status}.tmp; mv ${status}.tmp ${status}`
    return ['tmux', '-S', this.socket, '-f', join(this.dir, 'conf'), 'new-session', '-s', 'ui', pane]
  }

  private tmux(...args: string[]): Promise<{ ok: boolean; out: string }> {
    return ctl(['tmux', '-S', this.socket, ...args])
  }

  async release(): Promise<void> {
    const until = Date.now() + 10_000
    while (!(await this.tmux('has-session', '-t', 'ui')).ok) {
      if (Date.now() > until) throw new Error('tmux session did not start')
      await Bun.sleep(20)
    }
    const piped = await this.tmux('pipe-pane', '-o', '-t', 'ui', `cat >> ${quote(this.piped)}`)
    if (!piped.ok) throw new Error(`tmux pipe-pane failed: ${piped.out}`)
    writeFileSync(this.go, '')
  }

  async output(): Promise<string> {
    // pipe-pane writes through `cat`: give it a moment to flush what the program wrote last.
    await Bun.sleep(100)
    return existsSync(this.piped) ? readFileSync(this.piped).toString('latin1') : ''
  }

  exit(): Promise<Exit | null> {
    if (!existsSync(this.status)) return Promise.resolve(null)
    return Promise.resolve({ code: Number(readFileSync(this.status, 'utf8').trim()), signal: null })
  }

  async close(): Promise<void> {
    await this.tmux('kill-server')
    rmSync(this.dir, { recursive: true, force: true })
  }
}

/** `HERMES_ZELLIJ` names the `zellij` binary; the Zellij stacks are skipped without it. */
export function zellijBinary(): string | null {
  const path = process.env['HERMES_ZELLIJ'] ?? ''
  return path !== '' && existsSync(path) ? path : null
}

const kdl = (text: string): string => JSON.stringify(text)

/** Zellij in locked mode, no bars, no frames; its one pane runs the program in a tap. */
export class Zellij implements Front {
  // Zellij sizes its pane after the command starts; `script` started before that gives the UI
  // 80x24 and may miss the resize, so the UI would draw below the pane's last row.
  private readonly tap = new Tap(0.5)
  private readonly dir = mkdtempSync(join(tmpdir(), 'hermes-req-zj-'))

  constructor(private readonly bin: string) {}

  argv(program: readonly string[]): string[] {
    const [shell, ...args] = this.tap.argv(program)
    writeFileSync(
      join(this.dir, 'config.kdl'),
      [
        'default_mode "locked"',
        'pane_frames false',
        'simplified_ui true',
        'show_startup_tips false',
        'show_release_notes false',
        'session_serialization false',
        'mouse_mode true',
      ].join('\n'),
    )
    writeFileSync(
      join(this.dir, 'layout.kdl'),
      `layout {\n  pane command=${kdl(shell ?? 'sh')} close_on_exit=true {\n    args ${args.map(kdl).join(' ')}\n  }\n}\n`,
    )
    return [...this.env(), '--config', join(this.dir, 'config.kdl'), '--layout', join(this.dir, 'layout.kdl')]
  }

  /** Zellij with its homes and sockets in this front's directory. */
  private env(): string[] {
    const dir = this.dir
    return [
      'env',
      `HOME=${dir}`,
      `XDG_CONFIG_HOME=${dir}`,
      `XDG_CACHE_HOME=${dir}`,
      `XDG_DATA_HOME=${dir}`,
      `ZELLIJ_SOCKET_DIR=${join(dir, 'sock')}`,
      this.bin,
    ]
  }

  release(): Promise<void> {
    return Promise.resolve()
  }

  output(): Promise<string> {
    return this.tap.output()
  }

  exit(): Promise<Exit | null> {
    return this.tap.exit()
  }

  async close(): Promise<void> {
    await ctl([...this.env(), 'kill-all-sessions', '--yes'])
    await this.tap.close()
    rmSync(this.dir, { recursive: true, force: true })
  }
}
