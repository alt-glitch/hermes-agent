/**
 * The terminal the UI owns while it runs: raw input, the alternate screen, bracketed paste, focus
 * and mouse reports on; all of it put back on the way out, however the process ends.
 */

import { InputParser, type InputEvent } from './input'

const ESC = '\x1b'

/** How the UI holds the screen: the alternate screen with the mouse (the default), or inline. */
export interface ScreenMode {
  readonly inline: boolean
  /** Native mode leaves its frame in the normal screen: wipe it at exit for a clean shell prompt. */
  readonly clearOnExit: boolean
}

const FULLSCREEN: ScreenMode = { inline: false, clearOnExit: false }

function enterBytes(mode: ScreenMode): string {
  return [
    mode.inline ? '' : `${ESC}[?1049h${ESC}[2J${ESC}[H${ESC}[3J`, // alternate screen, cleared
    `${ESC}[?25l`,
    `${ESC}[?2004h`, // bracketed paste
    `${ESC}[?1004h`, // focus reports
    // Mouse buttons, drag and wheel with SGR coordinates; inline leaves the mouse to the terminal.
    mode.inline ? '' : `${ESC}[?1000h${ESC}[?1002h${ESC}[?1006h`,
  ].join('')
}

function leaveBytes(mode: ScreenMode): string {
  return [
    mode.inline ? '' : `${ESC}[?1006l${ESC}[?1002l${ESC}[?1000l`,
    `${ESC}[?1004l`,
    `${ESC}[?2004l`,
    `${ESC}[0m`,
    `${ESC}[?25h`,
    mode.inline ? '' : `${ESC}[?1049l`,
    mode.clearOnExit ? `${ESC}[2J${ESC}[H` : '',
  ].join('')
}

/** How long input must be quiet before a lone Esc counts as the Esc key. */
const ESCAPE_MS = 50

export interface TerminalIo {
  readonly stdin: NodeJS.ReadStream
  readonly stdout: NodeJS.WriteStream
}

export class Terminal {
  private readonly parser = new InputParser()
  private escapeTimer: ReturnType<typeof setTimeout> | null = null
  private active = false
  private onInput: (events: InputEvent[]) => void = () => {}
  private onResize: () => void = () => {}
  private readonly restore = (): void => this.leave()

  constructor(
    private readonly io: TerminalIo,
    readonly mode: ScreenMode = FULLSCREEN,
  ) {}

  get cols(): number {
    return this.io.stdout.columns || 80
  }

  get rows(): number {
    return this.io.stdout.rows || 24
  }

  enter(onInput: (events: InputEvent[]) => void, onResize: () => void): void {
    this.onInput = onInput
    this.onResize = onResize
    this.active = true
    this.io.stdin.setRawMode(true)
    this.io.stdin.on('data', this.read)
    this.io.stdin.resume()
    this.io.stdout.on('resize', this.resized)
    process.on('exit', this.restore)
    this.io.stdout.write(enterBytes(this.mode))
  }

  write(bytes: string): void {
    if (this.active && bytes !== '') this.io.stdout.write(bytes)
  }

  leave(): void {
    if (!this.active) return
    this.active = false
    if (this.escapeTimer !== null) clearTimeout(this.escapeTimer)
    this.io.stdin.off('data', this.read)
    this.io.stdout.off('resize', this.resized)
    process.off('exit', this.restore)
    try {
      this.io.stdout.write(leaveBytes(this.mode))
      this.io.stdin.setRawMode(false)
    } catch {
      // the terminal is gone (hang-up): nothing to restore
    }
    this.io.stdin.pause()
  }

  /**
   * Hand the terminal to another program (`$EDITOR`) until it exits: main screen, cooked mode,
   * no reads. Writes are dropped meanwhile; `run`'s end re-enters and repaints in full.
   */
  async suspend<T>(run: () => Promise<T>): Promise<T> {
    if (!this.active) return run()
    this.active = false
    if (this.escapeTimer !== null) clearTimeout(this.escapeTimer)
    this.escapeTimer = null
    this.io.stdin.off('data', this.read)
    this.io.stdout.write(leaveBytes({ ...this.mode, clearOnExit: false }))
    this.io.stdin.setRawMode(false)
    this.io.stdin.pause()
    try {
      return await run()
    } finally {
      this.active = true
      this.io.stdin.setRawMode(true)
      this.io.stdin.on('data', this.read)
      this.io.stdin.resume()
      this.io.stdout.write(enterBytes(this.mode))
      this.onResize()
    }
  }

  private readonly resized = (): void => this.onResize()

  private readonly read = (chunk: Buffer | string): void => {
    const bytes = typeof chunk === 'string' ? new TextEncoder().encode(chunk) : new Uint8Array(chunk)
    if (this.escapeTimer !== null) clearTimeout(this.escapeTimer)
    this.escapeTimer = null
    const events = this.parser.feed(bytes)
    if (events.length > 0) this.onInput(events)
    if (this.parser.pending) {
      this.escapeTimer = setTimeout(() => {
        this.escapeTimer = null
        const late = this.parser.idle()
        if (late.length > 0) this.onInput(late)
      }, ESCAPE_MS)
    }
  }
}
