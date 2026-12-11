/**
 * Inline (non-fullscreen) output: the UI draws in the terminal's normal screen, so what scrolls off
 * the top lands in the terminal's own scrollback (main's `HERMES_TUI_INLINE` / native mode).
 *
 * Lines that can no longer change (finished transcript rows) are printed once, in order, and become
 * ordinary terminal output. Below them a live region (the row still streaming, the prompt card, the
 * status rule, the composer) is redrawn in place: back to its top, clear to the end of the screen,
 * write it again. The live region is never taller than the screen, so its top is always reachable.
 */

import type { Line } from '../text/styled'
import type { ColorDepth } from './color'
import { Frame, rowBytes } from './screen'

const ESC = '\x1b'

export interface InlineFrame {
  /**
   * Every final block so far (the intro, then each finished row), top to bottom. The writer prints
   * the blocks it has not printed; a printed block is in the scrollback and stays as it was.
   */
  readonly committed: readonly (readonly Line[])[]
  readonly live: readonly Line[]
  /** The composer's cursor within `live`, or null to hide it. */
  readonly cursor: { readonly row: number; readonly col: number } | null
}

function bytesOf(lines: readonly Line[], cols: number, depth: ColorDepth): string[] {
  if (lines.length === 0) return []
  const frame = new Frame(cols, lines.length)
  lines.forEach((line, y) => frame.put(y, 0, line))
  return lines.map((_, y) => rowBytes(frame, y, depth))
}

export class InlineWriter {
  private printed = 0
  /** Rows between the live region's top and where the cursor was left. */
  private cursorUp = 0
  private drawn = false
  /** Rows of the live region last drawn. */
  private height = 0

  /** `depth` defaults to 24-bit only for callers not yet handed the terminal's depth. */
  constructor(private readonly depth: ColorDepth = 'truecolor') {}

  /** Bytes that bring the screen from the last draw to `next`. */
  draw(next: InlineFrame, cols: number, rows: number): string {
    let out = `${ESC}[?25l`
    if (this.drawn) out += `${this.cursorUp > 0 ? `${ESC}[${this.cursorUp}A` : ''}\r${ESC}[J`
    // A transcript cleared (/new) starts the count again; what was printed stays in scrollback.
    if (next.committed.length < this.printed) this.printed = 0
    for (const bytes of bytesOf(next.committed.slice(this.printed).flat(), cols, this.depth))
      out += `${bytes}\r\n`
    this.printed = next.committed.length
    const room = Math.max(1, rows - 1)
    const skip = Math.max(0, next.live.length - room)
    const live = bytesOf(next.live.slice(skip), cols, this.depth)
    out += live.join('\r\n')
    const last = Math.max(0, live.length - 1)
    this.height = live.length
    const cursor = next.cursor === null ? null : { row: next.cursor.row - skip, col: next.cursor.col }
    if (cursor !== null && cursor.row >= 0 && cursor.row <= last) {
      const up = last - cursor.row
      out += `${up > 0 ? `${ESC}[${up}A` : ''}\r${cursor.col > 0 ? `${ESC}[${cursor.col}C` : ''}${ESC}[?25h`
      this.cursorUp = cursor.row
    } else {
      this.cursorUp = last
    }
    this.drawn = true
    return out
  }

  /** Bytes that leave the cursor on a fresh line under the live region (at exit). */
  finish(): string {
    const down = Math.max(0, this.height - 1 - this.cursorUp)
    return `${down > 0 ? `${ESC}[${down}B` : ''}\r\n${ESC}[?25h`
  }
}
