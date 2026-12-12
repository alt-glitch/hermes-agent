/**
 * Bug class: a mouse selection copies other text than what was highlighted (main's selection fixes:
 * dfba3f3e51 right-click copy, 5b386ced71 selection perf, the wide-character and drag-direction
 * cases its ink fork handles in `selection.ts`).
 *
 * Property: for any lines (wide characters included) and any two points, the copied text does not
 * depend on the drag direction; it is exactly the highlighted cells in reading order, row by row,
 * each row's trailing blanks dropped and blank rows at either end left out; a selection over every
 * cell copies every line.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import { parseId } from '@hermes/wire'
import { App } from '../../src/app/app'
import { draw } from '../../src/app/layout'
import { parseLaunch } from '../../src/launch'
import { columnsOn, selectedText, type Cells, type Selection } from '../../src/model/selection'
import { Frame } from '../../src/term/screen'
import { Terminal } from '../../src/term/terminal'
import { Backend } from '../../src/wire/backend'

const WIDTH = 12
const textArb = fc
  .array(fc.constantFrom('a', 'b', ' ', '中', '😀', 'é', '-', 'x'), { maxLength: 10 })
  .map(parts => parts.join(''))
const linesArb = fc.array(textArb, { minLength: 1, maxLength: 6 })

function cellsOf(lines: readonly string[]): (line: number) => Cells {
  return line => {
    const frame = new Frame(WIDTH, 1)
    frame.put(0, 0, [{ text: lines[line] ?? '', style: {} }])
    return frame.rowCells(0)
  }
}

const pointArb = (lines: number) =>
  fc.record({ line: fc.integer({ min: 0, max: lines - 1 }), col: fc.integer({ min: 0, max: WIDTH - 1 }) })

describe('transcript selection', () => {
  test('a late system prompt count above the viewport does not move a drag or its copy', () => {
    const launch = parseLaunch({ HERMES_HOME: '/nonexistent' }, [], '/work', '1')
    const backend = new Backend({ ...launch, argv: [], env: {} }, () => {})
    const term = new Terminal({ stdin: process.stdin, stdout: process.stdout })
    let output = ''
    term.write = bytes => {
      output += bytes
    }
    const app = new App(launch, term, backend, () => {})
    app.session = parseId('SessionId', 'selection')
    app.status = 'ready'
    app.transcript.note('system', 'before')
    app.transcript.note('system', 'selected')
    const frame = new Frame(80, 24)
    draw(app, frame)
    const row = Array.from({ length: frame.rows }, (_, i) => frame.rowCells(i).join(''))
    const y = row.findIndex(line => line.includes('selected'))
    const x = frame.rowCells(y).indexOf('s')
    expect(x).toBeGreaterThan(0)
    const point = { kind: 'mouse' as const, x, y, button: 0, ctrl: false, alt: false, shift: false }
    app.pointer.mouse({ ...point, action: 'press' })
    app.facts.systemPromptChars = 1234
    draw(app, new Frame(80, 24))
    app.pointer.mouse({ ...point, x: x + 7, action: 'drag' })
    app.pointer.mouse({ ...point, x: x + 7, action: 'release' })
    const painted = new Frame(80, 24)
    draw(app, painted)
    expect(painted.cells[y * painted.cols + x]?.style.bg).toBe(app.theme.selectionBg)
    app.pointer.copySelection()
    expect(output).toBe(`\x1b]52;c;${Buffer.from('selected').toString('base64')}\x07`)
  })

  test('the copied text is the highlighted cells, whichever way the drag went', () => {
    fc.assert(
      fc.property(
        linesArb.chain(lines => fc.tuple(fc.constant(lines), pointArb(lines.length), pointArb(lines.length))),
        ([lines, a, b]) => {
          const cells = cellsOf(lines)
          const forward: Selection = { anchor: a, focus: b }
          const backward: Selection = { anchor: b, focus: a }
          expect(selectedText(forward, cells)).toBe(selectedText(backward, cells))
          const highlighted: string[] = []
          for (let line = 0; line < lines.length; line++) {
            const span = columnsOn(forward, line, WIDTH)
            if (span !== null) highlighted.push(cells(line).slice(span[0], span[1]).join('').trimEnd())
            else if (line > Math.min(a.line, b.line) && line < Math.max(a.line, b.line)) highlighted.push('')
          }
          while (highlighted.length > 0 && (highlighted[0] ?? '').trim() === '') highlighted.shift()
          while (highlighted.length > 0 && (highlighted.at(-1) ?? '').trim() === '') highlighted.pop()
          expect(selectedText(forward, cells)).toBe(highlighted.join('\n'))
        },
      ),
      { numRuns: 2000 },
    )
  })

  test('selecting every cell copies every line', () => {
    fc.assert(
      fc.property(linesArb, lines => {
        const all: Selection = {
          anchor: { line: 0, col: 0 },
          focus: { line: lines.length - 1, col: WIDTH - 1 },
        }
        const expected = lines.map(line => cellsOf([line])(0).join('').trimEnd())
        while (expected.length > 0 && (expected[0] ?? '').trim() === '') expected.shift()
        while (expected.length > 0 && (expected.at(-1) ?? '').trim() === '') expected.pop()
        expect(selectedText(all, cellsOf(lines))).toBe(expected.join('\n'))
      }),
      { numRuns: 500 },
    )
  })

  test('counterexample: a drag up from the middle of a wide character keeps both halves of it', () => {
    const cells = cellsOf(['ab中cd'])
    expect(selectedText({ anchor: { line: 0, col: 3 }, focus: { line: 0, col: 1 } }, cells)).toBe('b中')
  })
})
