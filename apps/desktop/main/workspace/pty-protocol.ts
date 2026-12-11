// The schema module alone: the terminal host is its own small bundle, without the channel table.
import * as s from '@hermes/desktop-ipc/schema'
/**
 * The messages between the main process and the terminal host (`pty-host.ts`), which owns every
 * pseudo-terminal so a native-module crash or a slow PTY never touches the main process.
 */

export type ToHost =
  | {
      readonly type: 'start'
      readonly id: string
      readonly file: string
      readonly args: readonly string[]
      readonly cwd: string
      readonly env: Readonly<Record<string, string>>
      readonly cols: number
      readonly rows: number
    }
  | { readonly type: 'write'; readonly id: string; readonly data: string }
  | { readonly type: 'resize'; readonly id: string; readonly cols: number; readonly rows: number }
  /** Ends the shell and every process in its terminal session; answered by `killed`. */
  | { readonly type: 'kill'; readonly id: string }

const id = s.string()

/** What the host accepts from main: the same build, but it crosses a process, so it is parsed. */
export const toHost: s.Schema<ToHost> = s.tagged(
  'type',
  s.looseObject({
    type: s.literal('start'),
    id,
    file: s.string(),
    args: s.array(s.string()),
    cwd: s.string(),
    env: s.record(s.string()),
    cols: s.number(),
    rows: s.number(),
  }),
  s.looseObject({ type: s.literal('write'), id, data: s.string() }),
  s.looseObject({ type: s.literal('resize'), id, cols: s.number(), rows: s.number() }),
  s.looseObject({ type: s.literal('kill'), id }),
)

export type FromHost =
  | { readonly type: 'started'; readonly id: string; readonly pid: number }
  | { readonly type: 'failed'; readonly id: string; readonly reason: string }
  | { readonly type: 'data'; readonly id: string; readonly data: string }
  | {
      readonly type: 'exit'
      readonly id: string
      readonly code: number | null
      readonly signal: string | null
    }
  | { readonly type: 'killed'; readonly id: string }
