/**
 * A program in a pseudo-terminal, seen through a terminal emulator (xterm.js, the emulator the
 * dashboard embeds the terminal UI in). The judge types into it and reads its screen.
 *
 * Replies the emulator produces (cursor position, device attributes) go back to the program, as a
 * real terminal's would.
 */

import { Unicode11Addon } from '@xterm/addon-unicode11'
import { Terminal } from '@xterm/headless'

export interface Launch {
  readonly argv: readonly string[]
  readonly env: Readonly<Record<string, string>>
  readonly cwd: string
  readonly cols: number
  readonly rows: number
}

/** One screen: plain text per row, and the same rows with style tags where style is not default. */
export interface Screen {
  readonly text: readonly string[]
  readonly styled: readonly string[]
}

export class Pty {
  private readonly term: Terminal
  private readonly proc: ReturnType<typeof Bun.spawn>
  private written = 0
  private lastOutput = Date.now()
  readonly started = performance.now()
  firstOutputAt: number | null = null
  exitCode: number | null = null
  /** OSC strings the program wrote that are not drawn (title, program status, resume), in order. */
  readonly oscs: { readonly code: number; readonly data: string }[] = []

  constructor(launch: Launch) {
    this.term = new Terminal({
      cols: launch.cols,
      rows: launch.rows,
      allowProposedApi: true,
      scrollback: 5000,
    })
    for (const code of [0, 1, 2, 52, 7501, 7577])
      this.term.parser.registerOscHandler(code, data => {
        this.oscs.push({ code, data })
        return false // the emulator still handles the ones it knows (the title)
      })
    this.term.loadAddon(new Unicode11Addon())
    this.term.unicode.activeVersion = '11'
    this.proc = Bun.spawn([...launch.argv], {
      cwd: launch.cwd,
      env: { ...launch.env },
      terminal: {
        cols: launch.cols,
        rows: launch.rows,
        data: (_terminal: unknown, chunk: Uint8Array) => {
          this.firstOutputAt ??= performance.now()
          this.lastOutput = Date.now()
          this.written += chunk.length
          this.term.write(chunk)
        },
      },
    })
    this.term.onData(reply => this.proc.terminal?.write(reply))
    void this.proc.exited.then(code => {
      this.exitCode = code
      return code
    })
  }

  get pid(): number {
    return this.proc.pid
  }

  write(bytes: string | Uint8Array): void {
    this.proc.terminal?.write(bytes)
  }

  resize(cols: number, rows: number): void {
    this.term.resize(cols, rows)
    this.proc.terminal?.resize(cols, rows)
  }

  /** Wait until the emulator has parsed everything received so far. */
  flush(): Promise<void> {
    return new Promise(resolve => this.term.write('', resolve))
  }

  /** The mouse reports the program asked the terminal for (`none` when it tracks no mouse). */
  async mouseTracking(): Promise<string> {
    await this.flush()
    return this.term.modes.mouseTrackingMode
  }

  idleFor(): number {
    return Date.now() - this.lastOutput
  }

  async screen(): Promise<Screen> {
    await this.flush()
    const buffer = this.term.buffer.active
    const text: string[] = []
    const styled: string[] = []
    for (let y = 0; y < this.term.rows; y++) {
      const line = buffer.getLine(buffer.viewportY + y)
      text.push(line?.translateToString(true) ?? '')
      styled.push(line === undefined ? '' : styleRow(line, this.term.cols))
    }
    return { text, styled }
  }

  /** Every line the emulator holds, scrollback first, and whether the alternate screen is up. */
  async everything(): Promise<{ lines: string[]; alternate: boolean }> {
    await this.flush()
    const buffer = this.term.buffer.active
    const lines: string[] = []
    for (let y = 0; y < buffer.length; y++) lines.push(buffer.getLine(y)?.translateToString(true) ?? '')
    return { lines, alternate: buffer.type === 'alternate' }
  }

  /** The cursor's row and column, when the program shows it. */
  cursor(): { row: number; col: number } {
    const buffer = this.term.buffer.active
    return { row: buffer.cursorY, col: buffer.cursorX }
  }

  async stop(): Promise<void> {
    this.proc.kill('SIGTERM')
    const ended = await Promise.race([this.proc.exited.then(() => true), Bun.sleep(3000).then(() => false)])
    if (!ended) this.proc.kill('SIGKILL')
    await this.proc.exited
    this.term.dispose()
  }
}

type Line = NonNullable<ReturnType<Terminal['buffer']['active']['getLine']>>
type Cell = NonNullable<ReturnType<Line['getCell']>>

function colorOf(cell: Cell, which: 'fg' | 'bg'): string {
  const rgb = which === 'fg' ? cell.isFgRGB() : cell.isBgRGB()
  const palette = which === 'fg' ? cell.isFgPalette() : cell.isBgPalette()
  const value = which === 'fg' ? cell.getFgColor() : cell.getBgColor()
  if (rgb) return `#${value.toString(16).padStart(6, '0')}`
  if (palette) return `p${value}`
  return ''
}

/** The visible style of a cell: on a blank only what paints a blank (background, inverse, lines). */
function styleOf(cell: Cell, blank: boolean): string {
  const parts: string[] = []
  const fg = blank ? '' : colorOf(cell, 'fg')
  const bg = colorOf(cell, 'bg')
  if (fg) parts.push(`fg=${fg}`)
  if (bg) parts.push(`bg=${bg}`)
  if (!blank && cell.isBold()) parts.push('b')
  if (!blank && cell.isDim()) parts.push('dim')
  if (!blank && cell.isItalic()) parts.push('i')
  if (cell.isUnderline()) parts.push('u')
  if (cell.isInverse()) parts.push('inv')
  if (cell.isStrikethrough()) parts.push('s')
  return parts.join(',')
}

/** A row as `text{fg=#ff0000,b}red text{/}text`, trailing default blanks dropped. */
function styleRow(line: Line, cols: number): string {
  let out = ''
  let open = ''
  let openBlank = '' // how a blank looks in the open style
  let pending = '' // blanks in default style, written only if something follows
  for (let x = 0; x < cols; x++) {
    const cell = line.getCell(x)
    if (cell === undefined || cell.getWidth() === 0) continue
    const chars = cell.getChars() || ' '
    const blank = chars === ' '
    const style = styleOf(cell, blank)
    if (blank && style === openBlank && open !== '') {
      pending += ' ' // a blank looks the same inside the open run: keep the run going
      continue
    }
    if (style === '' && open === '' && blank) {
      pending += ' '
      continue
    }
    if (blank && style === '' && open !== '') {
      out += '{/}'
      open = ''
      openBlank = ''
      pending += ' '
      continue
    }
    out += pending
    pending = ''
    if (style !== open) {
      if (open !== '') out += '{/}'
      if (style !== '') out += `{${style}}`
      open = style
      openBlank = blank ? style : styleOf(cell, true)
    }
    out += chars
  }
  if (open !== '') out += '{/}'
  // Blanks pending at the end are dropped: inside a run they only extend it.
  return out
}
