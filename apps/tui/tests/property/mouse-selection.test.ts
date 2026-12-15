/**
 * Selecting transcript text with the mouse (run/select.ts): what is copied is what is highlighted, whichever way
 * the drag went; a wide character is never cut in half; Ctrl+C with nothing selected leaves Ctrl+C to the app.
 * (The old bundle's selection.test.ts proved this for its own app; this is the terminal UI's.)
 */
import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { cellsOf, MouseSelection } from '../../src/run/select'
import type { Line } from '../../src/text/styled'
import type { Screen } from '../../src/views/screen'
import { NIGHT } from '../../src/views/palette'

function harness(rows: readonly Line[]) {
  const copies: string[] = []
  const screen = { rows, body: { top: 0, height: rows.length } } as unknown as Screen
  const sel = new MouseSelection({
    screen: () => screen,
    hold: () => false,
    follow: () => {},
    copy: text => (copies.push(text), true),
    render: () => {},
    theme: () => NIGHT,
  })
  return { sel, copies }
}

const lit = (rows: readonly Line[]): string[] =>
  rows.map(row =>
    row
      .filter(s => s.style.bg === NIGHT.selectionBg)
      .map(s => s.text)
      .join('')
      .trimEnd(),
  )

test('the copy is the highlighted cells, whichever way the drag went', () => {
  fc.assert(
    fc.property(
      fc.array(fc.string({ unit: fc.constantFrom('a', 'b', ' ', '界', '😀', 'é'), maxLength: 30 }), {
        minLength: 1,
        maxLength: 6,
      }),
      fc.nat(),
      fc.nat(),
      fc.nat(),
      fc.nat(),
      (texts, a, b, c, d) => {
        // Rows that start with text: the transcript's margin rule is its own case below.
        const rows: Line[] = texts.map(text => [{ text: `x${text}`, style: {} }])
        const { sel, copies } = harness(rows)
        const [y0, y1] = [a % rows.length, c % rows.length]
        const [x0, x1] = [b % 32, d % 32]
        sel.on('down', x0, y0, 0)
        sel.on('drag', x1, y1, 0)
        sel.on('up', x1, y1, 0)
        const painted = lit(sel.paint(rows))
        if (!sel.copy()) return
        const expected = painted.filter((_, i) => i >= Math.min(y0, y1) && i <= Math.max(y0, y1))
        // Blank rows at either end are left out of the copy; rows in between keep their place.
        const trimmed = expected.join('\n').replace(/^\n+|\n+$/g, '')
        expect((copies[0] ?? '').replace(/^\n+|\n+$/g, '')).toBe(trimmed)
      },
    ),
    { numRuns: 500 },
  )
})

test('a drag over every cell copies every row (blank rows at either end left out)', () => {
  fc.assert(
    fc.property(
      fc.array(fc.string({ unit: fc.constantFrom('a', 'b', ' ', '界', '😀', 'é'), maxLength: 12 }), {
        minLength: 1,
        maxLength: 6,
      }),
      texts => {
        const rows: Line[] = texts.map(text => [{ text: `x${text}`, style: {} }])
        const { sel, copies } = harness(rows)
        sel.on('down', 0, 0, 0)
        sel.on('drag', 40, rows.length - 1, 0)
        sel.on('up', 40, rows.length - 1, 0)
        expect(sel.copy()).toBe(true)
        expect(copies[0]).toBe(rows.map(row => cellsOf(row).join('').trimEnd()).join('\n'))
      },
    ),
    { numRuns: 300 },
  )
})

test('a wide character is selected whole or not at all', () => {
  const rows: Line[] = [[{ text: 'ab界cd', style: {} }]]
  expect(cellsOf(rows[0] ?? [])).toEqual(['a', 'b', '界', '', 'c', 'd'])
  const { sel, copies } = harness(rows)
  sel.on('down', 3, 0, 0) // the right half of 界
  sel.on('drag', 4, 0, 0)
  sel.on('up', 4, 0, 0)
  sel.copy()
  expect(copies[0]).toBe('c')
})

test('Ctrl+C with nothing selected is not taken', () => {
  const { sel } = harness([[{ text: 'hello', style: {} }]])
  expect(sel.copy()).toBe(false)
  sel.on('down', 1, 0, 0)
  sel.on('up', 1, 0, 0) // a click selects nothing
  expect(sel.copy()).toBe(false)
})

test("rows after the first lose the transcript's margin, as far as the first row is indented; code keeps its own", () => {
  const rows: Line[] = [
    [{ text: '  First line of the answer.', style: {} }],
    [{ text: '', style: {} }],
    [{ text: '      indented code', style: {} }],
    [{ text: '  Last line.', style: {} }],
  ]
  const { sel, copies } = harness(rows)
  sel.on('down', 2, 0, 0)
  sel.on('drag', 13, 3, 0)
  sel.on('up', 13, 3, 0)
  sel.copy()
  expect(copies[0]).toBe('First line of the answer.\n\n    indented code\nLast line.')
})
