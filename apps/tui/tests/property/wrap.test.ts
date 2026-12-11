/**
 * Bug class: wrapping loses, repeats or splits characters (main's resize and wrap fixes:
 * 7027ce42ef "input wrap parity", 3e01de0b09 composer lost after a resize burst, and T2's
 * duplicated tails once text is re-laid out).
 *
 * Property: at any width, the wrapped lines with their dropped break spaces and hard breaks put
 * back are exactly the input; every line fits (a single cluster wider than the line may overflow
 * a line of its own); no grapheme cluster is split; styles stay on the characters they were on.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import type { Span } from '../../src/text/styled'
import { graphemes, textWidth } from '../../src/text/width'
import { wrap } from '../../src/text/wrap'

const piece = fc.oneof(
  fc.constantFrom(
    'a',
    'word',
    'longerword',
    ' ',
    '  ',
    '\n',
    '中文',
    '😀',
    '👍🏽',
    'é',
    'é',
    '🇫🇷',
    '⠿',
    '─',
    '\t',
  ),
  fc.string({ maxLength: 6 }),
)
const spanArb: fc.Arbitrary<Span> = fc
  .tuple(fc.array(piece, { maxLength: 8 }), fc.constantFrom('#ff0000', '#00ff00', null))
  .map(([parts, fg]) => ({ text: parts.join(''), style: { fg } }))

function rebuild(lines: ReturnType<typeof wrap>): string {
  return lines.map(l => l.spans.map(s => s.text).join('') + l.dropped + (l.hard ? '\n' : '')).join('')
}

/** The colour of every drawn character, in order. */
function styleAt(all: readonly Span[]): (string | null | undefined)[] {
  return all.flatMap(s =>
    graphemes(s.text)
      .filter(g => g !== ' ' && g !== '\n')
      .map(() => s.style.fg),
  )
}

const wrapped = (line: string, width: number, edgeSpace = true): string[] =>
  wrap([{ text: line, style: {} }], width, { edgeSpace }).map(l => l.spans.map(s => s.text).join(''))

describe('wrap', () => {
  test('lines plus what was dropped are the input, every line fits, no cluster split', () => {
    fc.assert(
      fc.property(fc.array(spanArb, { maxLength: 5 }), fc.integer({ min: 1, max: 40 }), (spans, width) => {
        const input = spans.map(s => s.text).join('')
        const lines = wrap(spans, width)
        expect(rebuild(lines)).toBe(input)
        for (const line of lines) {
          const text = line.spans.map(s => s.text).join('')
          const clusters = graphemes(text)
          if (clusters.length > 1) expect(textWidth(text)).toBeLessThanOrEqual(width)
          expect(line.dropped).toMatch(/^ *$/)
        }
        // Clusters of the output, in order, are the input's clusters minus dropped spaces and breaks.
        const kept = lines.flatMap(l => graphemes(l.spans.map(s => s.text).join('')))
        const original = graphemes(input).filter(g => g !== '\n')
        let i = 0
        for (const g of kept) {
          while (i < original.length && original[i] !== g) {
            expect(original[i]).toBe(' ')
            i += 1
          }
          expect(original[i]).toBe(g)
          i += 1
        }
      }),
      { numRuns: 3000 },
    )
  })

  test('styles stay on their characters', () => {
    fc.assert(
      fc.property(fc.array(spanArb, { maxLength: 5 }), fc.integer({ min: 1, max: 30 }), (spans, width) => {
        expect(styleAt(wrap(spans, width).flatMap(l => l.spans))).toEqual(styleAt(spans))
      }),
      { numRuns: 1000 },
    )
  })

  test("Ink's rule: a word ending exactly at the edge carries the space after it to the next line", () => {
    // main's palette: `… (usage:` fills the line, ` /queue […]` starts the next one.
    expect(wrapped('fill me /queue xy', 7)).toEqual(['fill me', ' /queue', ' xy'])
    // wrap-ansi with trim:false: the carried space keeps a line when the word cannot sit beside it.
    expect(wrapped('ab cd', 2)).toEqual(['ab', ' ', 'cd'])
    expect(wrapped('ab cd', 2, false)).toEqual(['ab', 'cd'])
    expect(wrapped('ab c', 3)).toEqual(['ab', 'c'])
  })

  test('counterexample: a wide character in a one-cell line gets a line of its own', () => {
    const lines = wrap([{ text: 'a中b', style: {} }], 1)
    expect(lines.map(l => l.spans.map(s => s.text).join(''))).toEqual(['a', '中', 'b'])
  })
})
