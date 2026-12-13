/**
 * Bug class T21: markdown preprocessing rewrites text inside code (`notes/bugclasses/
 * desktop-tui-state.md`; 35 fixes in main, e.g. 612d8e44a2 a fence character inside a listing
 * ended the block, ddb56d0aa1 URLs inside code got chipped).
 *
 * Property: in any reply mixing prose (with `$5`, `*`, `_`, `~`, `<tag>`, URLs, `[n]`) and code
 * spans of one to three backticks and fenced blocks (backtick or tilde, longer closers, inside `>`
 * and `-`), every code span and every fenced line reaches the screen byte for byte, in order, and
 * nothing else is drawn as code.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import { renderMarkdown } from '../../src/view/markdown'
import { DARK } from '../../src/view/theme'

interface Piece {
  readonly source: string
  readonly code: readonly string[]
}

const proseWord = fc.constantFrom(
  'plain',
  'words',
  '$5',
  '$HOME',
  '*star*',
  '**bold**',
  '_under_',
  'snake_case_name',
  '~tilde~',
  '~~gone~~',
  '<tag>',
  'https://example.com/a_b',
  '[1]',
  '[link](https://x.y)',
  '\\*',
  'a|b',
  '#',
)
const prose = fc.array(proseWord, { minLength: 1, maxLength: 6 }).map(w => w.join(' '))

/** Code span content that a run of `ticks` backticks delimits: no run of exactly that length inside. */
function spanContent(ticks: number): fc.Arbitrary<string> {
  return fc
    .array(
      fc.constantFrom(
        'x',
        '$5',
        '*a*',
        '_b_',
        'https://e.com',
        '<i>',
        '~',
        '[1]',
        '\\',
        '|',
        '`',
        '``',
        ' ',
        'é',
      ),
      { minLength: 1, maxLength: 6 },
    )
    .map(parts => parts.join(''))
    .filter(
      text =>
        !new RegExp(`(^|[^\`])\`{${ticks}}([^\`]|$)`).test(text) &&
        !text.startsWith('`') &&
        !text.endsWith('`') &&
        text.trim() !== '',
    )
}

const codeSpan: fc.Arbitrary<Piece> = fc.integer({ min: 1, max: 3 }).chain(ticks =>
  spanContent(ticks).map(body => ({
    source: `${'`'.repeat(ticks)}${body}${'`'.repeat(ticks)}`,
    code: [body],
  })),
)

const paragraph: fc.Arbitrary<Piece> = fc
  .array(
    fc.oneof(
      prose.map((p): Piece => ({ source: p, code: [] })),
      codeSpan,
    ),
    { minLength: 1, maxLength: 5 },
  )
  .map(parts => ({
    source: parts.map(p => p.source).join(' '),
    code: parts.flatMap(p => p.code),
  }))

const fenceLine = fc
  .array(
    fc.constantFrom(
      'x = 1',
      '  indented',
      '$5 *a* _b_',
      'https://e.com',
      '``',
      '~~',
      '```not a closer```',
      '> quote',
      '- item',
      '# heading',
      '<tag>',
      '| a | b |',
      '',
    ),
    { maxLength: 1 },
  )
  .map(parts => parts.join(''))

const fence: fc.Arbitrary<Piece> = fc
  .tuple(
    fc.constantFrom('```', '````', '~~~'),
    fc.constantFrom('', 'python', 'sh', 'ts', 'text'),
    fc.array(fenceLine, { minLength: 1, maxLength: 4 }),
    fc.boolean(),
    fc.constantFrom('', '> ', '- '),
  )
  .map(([marker, lang, lines, longer, container]) => {
    const closer = longer ? `${marker}${marker[0]}` : marker
    // A fence's own lines may not close it: a line of only the marker character is not generated.
    const body = lines.filter(l => !new RegExp(`^ {0,3}\\${marker[0]}{3,}\\s*$`).test(l))
    const indent = container === '- ' ? '  ' : container
    const source = [
      `${container}${marker}${lang}`,
      ...body.map(l => `${indent}${l}`),
      `${indent}${closer}`,
    ].join('\n')
    return { source, code: body }
  })

const reply = fc.array(fc.oneof(paragraph, fence), { minLength: 1, maxLength: 5 }).map(blocks => ({
  source: blocks.map(b => b.source).join('\n\n'),
  code: blocks.flatMap(b => b.code),
}))

/** Code drawn on screen: each run of code-styled spans on a line, in order. */
function codeOnScreen(source: string): string[] {
  const out: string[] = []
  // No wrapping at all (width and prose measure both unbounded): code runs are compared whole.
  for (const line of renderMarkdown(source, DARK, 100_000, 100_000)) {
    let run: string | null = null
    for (const span of line) {
      if (span.style.code) run = (run ?? '') + span.text
      else if (run !== null) {
        out.push(run)
        run = null
      }
    }
    if (run !== null) out.push(run)
  }
  return out
}

describe('markdown keeps code byte for byte', () => {
  test('code spans and fenced lines reach the screen unchanged and in order', () => {
    fc.assert(
      fc.property(reply, ({ source, code }) => {
        // An empty fenced line has no code span to see; compare the lines that hold text.
        expect(codeOnScreen(source)).toEqual(code.filter(c => c !== ''))
      }),
      { numRuns: 2000 },
    )
  })

  test('counterexamples from main: dollars, double-backtick spans with URLs, a longer fence inside a fence', () => {
    expect(codeOnScreen('run `$HOME/bin` and `$5 and $6`')).toEqual(['$HOME/bin', '$5 and $6'])
    expect(codeOnScreen('x ``a ` https://e.com b`` y')).toEqual(['a ` https://e.com b'])
    expect(codeOnScreen('````\nfoo\n```\nbar\n````')).toEqual(['foo', '```', 'bar'])
    expect(codeOnScreen('list:\n- ```\n  code https://x.com\n  ```')).toEqual(['code https://x.com'])
  })
})

test('prose wraps at the reading measure at any width; a code line keeps the full width', () => {
  const words = Array.from({ length: 60 }, (_, i) => `word${i}`).join(' ')
  const code = 'x'.repeat(150)
  const rows = renderMarkdown(`${words}\n\n\`\`\`\n${code}\n\`\`\``, DARK, 190).map(l =>
    l.map(s => s.text).join(''),
  )
  const texts = rows.filter(r => r.includes('word'))
  expect(texts.length).toBeGreaterThan(1)
  for (const r of texts) expect(r.length).toBeLessThanOrEqual(100)
  expect(rows.some(r => r.includes(code))).toBe(true)
})
