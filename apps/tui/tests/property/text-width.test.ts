/**
 * Bug class: the layout measures text one way and the renderer draws it another, so a row is wider on screen
 * than it was laid out and its right column falls off the edge (a session title with 🏳️‍🌈 under a terminal that
 * does not join clusters: my MP7 captures, switcher__browse-2110-sessions).
 *
 * Property: under each width method the renderer can use, a line's measured width is the renderer's own measure
 * of that line, and `truncate` keeps a line within the cells it was given.
 */

import { afterAll, expect, test } from 'bun:test'
import fc from 'fast-check'
import { measureEditText, type WidthMethod } from '@opentui/core'
import { textWidth, truncate, useWidthMethod } from '../../src/text/width'

const cluster = fc.constantFrom(
  'a',
  ' ',
  'word',
  '中',
  'é',
  'é',
  '😀',
  '👍🏽',
  '🇫🇷',
  '🏳️‍🌈',
  '🐻‍❄️',
  '❤️‍🔥',
  '🧑🏽‍🚀',
  '⚠️',
  '★',
  '…',
  'ｱ',
  '​',
)
const line = fc.array(cluster, { maxLength: 40 }).map(parts => parts.join(''))

afterAll(() => {
  useWidthMethod('unicode')
})

test.each(['unicode', 'wcwidth'] as const)(
  'a line measures as the renderer draws it (%s)',
  (m: WidthMethod) => {
    useWidthMethod(m)
    fc.assert(
      fc.property(line, fc.nat(60), (text, cells) => {
        expect(textWidth(text)).toBe(measureEditText(text, { widthMethod: m }))
        expect(measureEditText(truncate(text, cells), { widthMethod: m })).toBeLessThanOrEqual(cells)
      }),
    )
  },
)

test('a ZWJ emoji is one 2-cell cluster where the terminal joins clusters, its code points where it does not', () => {
  useWidthMethod('unicode')
  expect(textWidth('🏳️‍🌈 title')).toBe(8)
  expect(useWidthMethod('wcwidth')).toBe(true)
  expect(textWidth('🏳️‍🌈 title')).toBe(9)
  expect(useWidthMethod('wcwidth')).toBe(false)
})
