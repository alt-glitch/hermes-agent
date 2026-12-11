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
