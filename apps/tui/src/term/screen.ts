/**
 * The screen as a grid of cells, and the bytes that turn one grid into the next.
 *
 * A frame is built from scratch each render (cheap: rows x cols cells). `paint` compares it with
 * the previous frame row by row and writes only the changed runs: cursor move, style, text. A
 * resize or the first frame repaints everything. Wide characters take two cells; the second is a
 * continuation that is never written on its own.
 *
 * Colours are written at the depth the terminal has (`color.ts`), decided once by the caller. Every
 * style change starts from SGR 0, so no attribute (bold, dim) outlives the cells it was on (O10).
 */

import { sameStyle, type Line, type Style } from '../text/styled'
import { colorParams, type ColorDepth } from './color'
import { clusterWidth, graphemes } from '../text/width'

interface Cell {
  ch: string
  /** 1, 2, or 0 for the right half of a wide character. */
  w: number
  style: Style
}

const BLANK: Style = {}

export class Frame {
  readonly cells: Cell[]
  cursor: { row: number; col: number } | null = null

  constructor(
    readonly cols: number,
    readonly rows: number,
  ) {
    this.cells = Array.from({ length: cols * rows }, () => ({ ch: ' ', w: 1, style: BLANK }))
  }

  /** Draw a styled line at (row, col), clipped at `maxCol` (exclusive; default the right edge). */
  put(row: number, col: number, line: Line, maxCol = this.cols): number {
    if (row < 0 || row >= this.rows) return col
    let x = col
    const limit = Math.min(maxCol, this.cols)
    for (const span of line) {
      for (const g of graphemes(span.text)) {
        const w = g === '\t' ? 1 : clusterWidth(g)
        if (w === 0) continue
        if (x + w > limit) return x
        if (x >= 0) {
          this.set(row, x, g === '\t' ? ' ' : g, w, span.style)
          if (w === 2) this.set(row, x + 1, '', 0, span.style)
        }
        x += w
      }
    }
    return x
  }

  /** Paint `width` cells from (row, col) in a style (a background, a selection). */
  fill(row: number, col: number, width: number, style: Style, ch = ' '): void {
    for (let x = col; x < Math.min(col + width, this.cols); x++) this.set(row, x, ch, 1, style)
  }

  private set(row: number, col: number, ch: string, w: number, style: Style): void {
    const cell = this.cells[row * this.cols + col]
    if (cell === undefined) return
    // Overwriting half of a wide character blanks its other half.
    if (cell.w === 2 && w !== 2) {
      const right = this.cells[row * this.cols + col + 1]
      if (right !== undefined) Object.assign(right, { ch: ' ', w: 1 })
    }
    if (cell.w === 0 && col > 0) {
      const left = this.cells[row * this.cols + col - 1]
      if (left !== undefined && left.w === 2) Object.assign(left, { ch: ' ', w: 1 })
    }
    cell.ch = ch
    cell.w = w
    cell.style = style
  }

  /** A row's cells as text, one string per cell (`''` for the right half of a wide character). */
  rowCells(row: number): string[] {
    const out: string[] = []
    for (let x = 0; x < this.cols; x++) {
      const cell = this.cells[row * this.cols + x]
      out.push(cell === undefined || cell.style.noSelect === true ? '' : cell.ch)
    }
    return out
  }

  /** Lay a background over `[from, to)` of a row, keeping each cell's text and colour (a selection). */
  tint(row: number, from: number, to: number, bg: string): void {
    for (let x = Math.max(0, from); x < Math.min(to, this.cols); x++) {
      const cell = this.cells[row * this.cols + x]
      if (cell !== undefined) cell.style = { ...cell.style, bg }
    }
  }

  /** The text of a row (for tests and the active-session title). */
  rowText(row: number): string {
    let out = ''
    for (let x = 0; x < this.cols; x++) out += this.cells[row * this.cols + x]?.ch ?? ''
    return out
  }
}

const ESC = '\x1b'

export function sgr(style: Style, depth: ColorDepth): string {
  const codes = ['0']
  if (style.bold) codes.push('1')
  if (style.dim) codes.push('2')
  if (style.italic) codes.push('3')
  if (style.underline) codes.push('4')
  if (style.inverse) codes.push('7')
  if (style.strike) codes.push('9')
  const fg = style.fg ? colorParams(style.fg, 'fg', depth) : ''
  const bg = style.bg ? colorParams(style.bg, 'bg', depth) : ''
  if (fg !== '') codes.push(fg)
  if (bg !== '') codes.push(bg)
  return `${ESC}[${codes.join(';')}m`
}

/** A hyperlink target as OSC 8 may carry it: one with a control character is no link at all. */
function linkTarget(style: Style): string {
  const url = style.link ?? ''
  for (let i = 0; i < url.length; i++) {
    const c = url.charCodeAt(i)
    if (c < 0x20 || (c >= 0x7f && c <= 0x9f)) return ''
  }
  return url
}

function cellsEqual(a: Cell | undefined, b: Cell | undefined): boolean {
  return a !== undefined && b !== undefined && a.ch === b.ch && a.w === b.w && sameStyle(a.style, b.style)
}

/**
 * Bytes that turn `prev` (null: unknown screen) into `next`. `depth` defaults to 24-bit only for
 * callers not yet handed the terminal's depth; the UI passes `colorDepth(env)`.
 */
export function paint(prev: Frame | null, next: Frame, depth: ColorDepth = 'truecolor'): string {
  const full = prev === null || prev.cols !== next.cols || prev.rows !== next.rows
  let out = `${ESC}[?25l${full ? `${ESC}[0m${ESC}[2J` : ''}`
  let style: Style | null = null
  let link = ''
  for (let y = 0; y < next.rows; y++) {
    let first = 0
    let last = next.cols - 1
    if (!full) {
      while (
        first < next.cols &&
        cellsEqual(prev.cells[y * next.cols + first], next.cells[y * next.cols + first])
      )
        first++
      if (first === next.cols) continue
      while (last > first && cellsEqual(prev.cells[y * next.cols + last], next.cells[y * next.cols + last]))
        last--
    }
    // Start on the left half of a wide character, end after the right half.
    if (first > 0 && next.cells[y * next.cols + first]?.w === 0) first--
    if (next.cells[y * next.cols + last]?.w === 2) last++
    out += `${ESC}[${y + 1};${first + 1}H`
    for (let x = first; x <= Math.min(last, next.cols - 1); x++) {
      const cell = next.cells[y * next.cols + x]
      if (cell === undefined || cell.w === 0) continue
      if (style === null || !sameStyle(style, cell.style)) {
        out += sgr(cell.style, depth)
        style = cell.style
      }
      const target = linkTarget(cell.style)
      if (target !== link) {
        out += `${ESC}]8;;${target}${ESC}\\`
        link = target
      }
      out += cell.ch
    }
  }
  if (link !== '') out += `${ESC}]8;;${ESC}\\`
  out += `${ESC}[0m`
  if (next.cursor !== null) out += `${ESC}[${next.cursor.row + 1};${next.cursor.col + 1}H${ESC}[?25h`
  return out
}

/**
 * One row of a frame as bytes with no cursor movement, trailing default blanks left out (inline
 * mode writes rows in the terminal's own flow). Ends with the style reset.
 */
export function rowBytes(frame: Frame, y: number, depth: ColorDepth = 'truecolor'): string {
  let end = frame.cols
  while (end > 0) {
    const cell = frame.cells[y * frame.cols + end - 1]
    if (cell === undefined || cell.ch !== ' ' || cell.style.bg !== undefined || cell.style.inverse) break
    end--
  }
  let out = ''
  let style: Style | null = null
  let link = ''
  for (let x = 0; x < end; x++) {
    const cell = frame.cells[y * frame.cols + x]
    if (cell === undefined || cell.w === 0) continue
    if (style === null || !sameStyle(style, cell.style)) {
      out += sgr(cell.style, depth)
      style = cell.style
    }
    const target = linkTarget(cell.style)
    if (target !== link) {
      out += `${ESC}]8;;${target}${ESC}\\`
      link = target
    }
    out += cell.ch
  }
  if (link !== '') out += `${ESC}]8;;${ESC}\\`
  return `${out}${ESC}[0m`
}
