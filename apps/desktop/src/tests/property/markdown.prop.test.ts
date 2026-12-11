/**
 * T21: preprocessing never changes the content or count of code (inline code, fenced and indented
 * code, math), whatever the prose rewrite does (notes/bugclasses/desktop-tui-state.md). The
 * generator mixes prose with one- to three-backtick spans, fences inside quotes and lists, tilde
 * fences, longer closers and indented blocks, all holding URLs, `$n`, `[n]`, `~` and `<tag>`.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'
import type { Nodes, PhrasingContent, Root } from 'mdast'

import { parseMarkdown, rewriteProse, type ProseRewrite } from '../../markdown/parse'
import { holds } from './support/holds'

const CODE_TYPES = new Set(['inlineCode', 'code', 'inlineMath', 'math'])

/** Every code node's type and value, in document order. */
const codeOf = (tree: Root): string[] => {
  const out: string[] = []
  const walk = (node: Nodes): void => {
    if (CODE_TYPES.has(node.type) && 'value' in node) out.push(`${node.type}:${node.value}`)
    if ('children' in node) for (const child of node.children) walk(child as Nodes)
  }
  walk(tree)
  return out
}

/** A hostile prose rewrite: escapes dollars, autolinks URLs, chips `[n]`, drops tildes. */
const hostile: ProseRewrite = text => {
  const parts = text.value.split(/(https?:\/\/\S+)/)
  return parts.flatMap((part, i): PhrasingContent[] =>
    i % 2 === 1
      ? [{ type: 'link' as const, url: part, children: [{ type: 'text' as const, value: part }] }]
      : part === ''
        ? []
        : [
            {
              type: 'text' as const,
              value: part
                .replaceAll('$', '\\$')
                .replaceAll('~', '')
                .replace(/\[(\d)\]/g, '⟨$1⟩'),
            },
          ],
  )
}

const word = fc.constantFrom(
  'run',
  'see',
  'https://e.com/x',
  '$HOME/bin',
  '$5',
  '[1]',
  '~',
  '<tag>',
  'a',
  '`',
  '``',
  '\\',
)
const span = fc
  .tuple(fc.integer({ min: 1, max: 3 }), fc.array(word, { minLength: 1, maxLength: 3 }))
  .map(([n, ws]) => {
    const ticks = '`'.repeat(n)
    return `${ticks} ${ws.join(' ')} ${ticks}`
  })
const prose = fc.array(fc.oneof(word, span), { minLength: 1, maxLength: 6 }).map(ws => ws.join(' '))
const fence = fc
  .tuple(
    fc.constantFrom('```', '~~~', '````'),
    fc.array(fc.oneof(word, fc.constant('```')), { maxLength: 4 }),
    fc.constantFrom('', '> ', '- ', '  '),
    fc.boolean(),
  )
  .map(([marker, body, prefix, longer]) => {
    const close = longer ? `${marker}\`` : marker
    return [`${prefix}${marker}`, ...body.map(line => `${prefix}${line}`), `${prefix}${close}`].join('\n')
  })
const indented = fc.array(word, { minLength: 1, maxLength: 3 }).map(ws => ws.map(w => `    ${w}`).join('\n'))
const doc = fc
  .array(fc.oneof(prose, fence, indented), { minLength: 1, maxLength: 5 })
  .map(blocks => blocks.join('\n\n'))

describe('markdown', () => {
  test('a prose rewrite leaves every code node as it was, in number and in content', () => {
    holds(
      fc.property(doc, source => {
        const tree = parseMarkdown(source)
        expect(codeOf(rewriteProse(tree, hostile))).toEqual(codeOf(tree))
      }),
      1000,
    )
  })

  test('counterexamples from main: dollars in code, a double-backtick span holding a backtick, a longer fence closer, a fence in a list', () => {
    for (const source of [
      'run `$HOME/bin` and `$5 and $6`',
      'x ``a ` https://e.com b`` y',
      '```\nfoo\n````\nbar\n```',
      'list:\n- ```\n  code https://x.com\n  ```',
    ]) {
      const tree = parseMarkdown(source)
      expect(codeOf(rewriteProse(tree, hostile))).toEqual(codeOf(tree))
    }
    expect(codeOf(parseMarkdown('run `$HOME/bin` and `$5 and $6`'))).toEqual([
      'inlineCode:$HOME/bin',
      'inlineCode:$5 and $6',
    ])
  })
})
