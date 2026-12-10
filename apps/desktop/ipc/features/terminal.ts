/**
 * The embedded terminal: a shell on a pseudo-terminal, owned by the window that started it.
 *
 * The renderer starts one, listens on `terminal.output` and `terminal.exited` (one channel each,
 * the terminal's id in the payload), then sends `terminal.attach`: output produced before the
 * attach is held (the last 1 MB) and delivered then, so nothing is lost to the race between the
 * start's answer and the listener. Every shell ends when its window closes or the app quits.
 */

import * as s from '../schema.ts'
import { id, invoke, out, path, push, send } from '../define.ts'

export type TerminalStart =
  | {
      readonly ok: true
      readonly id: string
      /** The shell's name, e.g. `zsh`, `bash`, `pwsh.exe`. */
      readonly shell: string
      readonly cwd: string
    }
  | { readonly ok: false; readonly reason: string }

export interface TerminalOutput {
  readonly id: string
  readonly data: string
}

export interface TerminalExit {
  readonly id: string
  readonly code: number | null
  readonly signal: string | null
}

const cols = s.number({ int: true, min: 2, max: 1000 })
const rows = s.number({ int: true, min: 2, max: 500 })

export const terminalChannels = {
  /** `cwd` outside the granted workspaces (or missing) starts in the home folder. */
  'terminal.start': invoke(s.object({ cwd: s.optional(path), cols, rows }), out<TerminalStart>()),
  'terminal.attach': send(s.object({ id })),
  'terminal.write': send(s.object({ id, data: s.string({ max: 1 << 20 }) })),
  'terminal.resize': send(s.object({ id, cols, rows })),
  /** Where the shell is now (after the user's `cd`), so a reopened tab starts there; null if unknown. */
  'terminal.cwd': invoke(s.object({ id }), out<string | null>()),
  'terminal.dispose': send(s.object({ id })),
  'terminal.output': push(out<TerminalOutput>()),
  'terminal.exited': push(out<TerminalExit>()),
} as const
