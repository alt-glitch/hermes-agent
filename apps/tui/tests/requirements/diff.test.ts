/**
 * Terminal requirements O10 and O11 (`notes/plans/terminal.md` section 3) as properties of the
 * cell diff, with xterm.js as the terminal that reads the bytes.
 *
 * O10 (31f62d76af): a transition that drops bold or dim must turn it off (SGR 22); a renderer
 * that only adds attributes leaves later cells bold or dim. O11 (caae35a005): a cell holding a
 * base character with combining marks must be wholly replaced when the cell changes, never keep
 * a mark on the new character.
 *
 * Property: for any two frames of one size, the screen after drawing the first and then the diff
 * to the second equals the screen after drawing the second from scratch, cell by cell (text,
 * width, colours, attributes), and both show exactly the second frame's text.
 */

import { describe, expect, test } from 'bun:test'
import { Unicode11Addon } from '@xterm/addon-unicode11'
import { Terminal as Xterm } from '@xterm/headless'
import fc from 'fast-check'
import { Frame, paint } from '../../src/term/screen'
import type { Span, Style } from '../../src/text/styled'

const style: fc.Arbitrary<Style> = fc.record(
  {
    bold: fc.boolean(),
    dim: fc.boolean(),
    italic: fc.boolean(),
    underline: fc.boolean(),
    inverse: fc.boolean(),
    fg: fc.constantFrom('#ff0000', '#00ff00', '#123456'),
    bg: fc.constantFrom('#000080', '#808000'),
  },
  { requiredKeys: [] },
)

// Clusters every Unicode 11 terminal agrees on the width of: ASCII, CJK, combining marks, an emoji.
const cluster = fc.constantFrom('a', 'b', ' ', 'x', '中', '文', 'é', 'ạ̈', 'ñ', '😀')

const span: fc.Arbitrary<Span> = fc.record({
  text: fc.array(cluster, { minLength: 1, maxLength: 6 }).map(cs => cs.join('')),
  style,
})

interface Picture {
  readonly cols: number
  readonly rows: number
  readonly lines: readonly (readonly Span[])[]
}

function frameOf(picture: Picture): Frame {
  const frame = new Frame(picture.cols, picture.rows)
  picture.lines.forEach((line, y) => frame.put(y, 0, line))
  return frame
}

const size = fc.record({ cols: fc.integer({ min: 1, max: 10 }), rows: fc.integer({ min: 1, max: 3 }) })
const lines = (rows: number): fc.Arbitrary<Span[][]> =>
  fc.array(fc.array(span, { maxLength: 3 }), { minLength: rows, maxLength: rows })

const pair = size.chain(({ cols, rows }) =>
  fc.record({
    a: lines(rows).map(l => ({ cols, rows, lines: l })),
    b: lines(rows).map(l => ({ cols, rows, lines: l })),
  }),
)

interface CellView {
  readonly text: string
  readonly width: number
  readonly attrs: string
}

async function screenAfter(cols: number, rows: number, bytes: string): Promise<CellView[][]> {
  const term = new Xterm({ cols, rows, allowProposedApi: true, scrollback: 0 })
  term.loadAddon(new Unicode11Addon())
  term.unicode.activeVersion = '11'
  await new Promise<void>(resolve => term.write(bytes, resolve))
  const buffer = term.buffer.active
  const out: CellView[][] = []
  for (let y = 0; y < rows; y++) {
    const line = buffer.getLine(y)
    const row: CellView[] = []
    for (let x = 0; x < cols; x++) {
      const cell = line?.getCell(x)
      if (cell === undefined) continue
      const attrs = [
        cell.isFgRGB() ? cell.getFgColor() : -1,
        cell.isBgRGB() ? cell.getBgColor() : -1,
        cell.isBold(),
        cell.isDim(),
        cell.isItalic(),
        cell.isUnderline(),
        cell.isInverse(),
      ].join(',')
      // A blank the program wrote and one it never touched look the same.
      row.push({
        text: cell.getChars() === '' && cell.getWidth() === 1 ? ' ' : cell.getChars(),
        width: cell.getWidth(),
        attrs,
      })
    }
    out.push(row)
  }
  term.dispose()
  return out
}

/** A frame's text per row as the terminal stores it: each cell's cluster, `''` for wide halves. */
function frameText(frame: Frame): string[][] {
  return Array.from({ length: frame.rows }, (_, y) => frame.rowCells(y))
}

describe('cell diff (O10, O11)', () => {
  test('drawing a diff over a frame equals drawing the next frame from scratch', async () => {
    await fc.assert(
      fc.asyncProperty(pair, async ({ a, b }) => {
        const prev = frameOf(a)
        const next = frameOf(b)
        const diffed = await screenAfter(b.cols, b.rows, paint(null, prev) + paint(prev, next))
        const fresh = await screenAfter(b.cols, b.rows, paint(null, next))
        expect(diffed).toEqual(fresh)
        expect(fresh.map(row => row.map(c => c.text))).toEqual(frameText(next))
      }),
      {
        numRuns: 300,
        examples: [
          // O10: bold then plain in the same cells.
          [
            {
              a: { cols: 3, rows: 1, lines: [[{ text: 'abc', style: { bold: true, dim: true } }]] },
              b: { cols: 3, rows: 1, lines: [[{ text: 'abc', style: {} }]] },
            },
          ],
          // O11: a combining cluster replaced by a plain letter.
          [
            {
              a: { cols: 2, rows: 1, lines: [[{ text: 'éx', style: {} }]] },
              b: { cols: 2, rows: 1, lines: [[{ text: 'ex', style: {} }]] },
            },
          ],
        ],
      },
    )
  }, 60_000)
})
