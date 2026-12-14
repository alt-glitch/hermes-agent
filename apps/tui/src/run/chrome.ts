/** What the terminal UI asks of the terminal it runs in, besides the screen (`main.ts` builds it on OpenTUI). */

import type { Line } from '../text/styled'
import type { ReportSink } from './reports'

export interface Chrome extends ReportSink {
  readonly notify: (text: string) => void
  readonly copy: (text: string) => boolean
  /** Stop the process as a shell's job (Ctrl+Z); the terminal is restored first and taken back on `fg`. */
  readonly suspend: () => void
  /** The draft in `$VISUAL`/`$EDITOR`; the edited text, or null when the editor failed. */
  readonly edit: (text: string) => Promise<string | null>
  /** Mouse tracking on or off (`/mouse`); whether it is now on. */
  readonly mouse?: (on?: boolean) => boolean
  /** Inline mode: rows printed once into the terminal's own scrollback, above the frame. */
  readonly scrollback?: (rows: readonly Line[]) => void
  /** `hermes ARGS` in this terminal with the UI suspended (`/setup`): its exit code, or why it did not start. */
  readonly hermes?: (
    args: readonly string[],
  ) => Promise<{ readonly code: number | null; readonly error?: string }>
}

/** A terminal that takes nothing (tests that drive the app without one). */
export const NO_CHROME: Chrome = {
  write: () => {},
  status: () => {},
  notify: () => {},
  copy: () => false,
  suspend: () => {},
  edit: async () => null,
}
