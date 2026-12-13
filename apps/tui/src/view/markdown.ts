/**
 * Markdown to styled terminal lines, as main draws an assistant reply (`INVENTORY.md` §3.8).
 *
 * One parse: blocks (with list items and quotes as containers) and, inside them, inline tokens
 * where code spans are found first. Everything that changes prose (dropping `**`, turning `[a](u)`
 * into a link) acts on prose tokens only, so code spans and fenced blocks reach the screen byte
 * for byte (bug class T21: no pass rewrites text inside code).
 */

import type { Line, Span, Style } from '../text/styled'
import { textWidth } from '../text/width'
import { wrap } from '../text/wrap'
import { highlight } from './syntax'
import type { Theme } from './theme'

export interface Inline {
  readonly text: string
  readonly code?: boolean
  readonly bold?: boolean
  readonly italic?: boolean
  readonly strike?: boolean
  readonly href?: string
}

export type Block =
  | { readonly kind: 'heading'; readonly gap: boolean; readonly inline: readonly Inline[] }
  | { readonly kind: 'paragraph'; readonly gap: boolean; readonly lines: readonly (readonly Inline[])[] }
  | { readonly kind: 'list'; readonly gap: boolean; readonly items: readonly ListItem[] }
  | { readonly kind: 'quote'; readonly gap: boolean; readonly blocks: readonly Block[] }
  | { readonly kind: 'code'; readonly gap: boolean; readonly lang: string; readonly lines: readonly string[] }
  | {
      readonly kind: 'table'
      readonly gap: boolean
      readonly header: readonly (readonly Inline[])[]
      readonly rows: readonly (readonly (readonly Inline[])[])[]
    }
  | { readonly kind: 'rule'; readonly gap: boolean }

export interface ListItem {
  /** `•` for a bullet, `3.` for an ordered item. */
  readonly marker: string
  readonly task: 'done' | 'open' | null
  readonly blocks: readonly Block[]
}

// ---- blocks ------------------------------------------------------------------------------------

const FENCE_OPEN = /^( {0,3})(`{3,}|~{3,})[ \t]*([^\s`]*)[^`]*$/
const HEADING = /^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$/
const RULE = /^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$/
const QUOTE = /^ {0,3}> ?/
const ITEM = /^( {0,3})([-*+]|\d{1,9}[.)])([ \t]+|$)(.*)$/
const TABLE_DELIMITER = /^ {0,3}\|?[ \t]*:?-+:?[ \t]*(\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$/

const blank = (line: string): boolean => line.trim() === ''
const indentOf = (line: string): number => line.length - line.trimStart().length

function startsBlock(line: string, next: string | undefined): boolean {
  return (
    FENCE_OPEN.test(line) ||
    HEADING.test(line) ||
    RULE.test(line) ||
    QUOTE.test(line) ||
    ITEM.test(line) ||
    (line.includes('|') && next !== undefined && TABLE_DELIMITER.test(next) && next.includes('-'))
  )
}

export function parse(source: string): Block[] {
  return parseLines(source.replace(/\r\n?/g, '\n').split('\n'))
}

function parseLines(lines: readonly string[]): Block[] {
  const blocks: Block[] = []
  let i = 0
  let gap = false
  while (i < lines.length) {
    const line = lines[i] ?? ''
    if (blank(line)) {
      gap = blocks.length > 0
      i += 1
      continue
    }
    const [block, next] = parseBlock(lines, i, gap)
    blocks.push(block)
    i = next
    gap = false
  }
  return blocks
}

function parseBlock(lines: readonly string[], i: number, gap: boolean): [Block, number] {
  const line = lines[i] ?? ''
  const fence = FENCE_OPEN.exec(line)
  if (fence !== null) return parseFence(lines, i, gap, fence)
  const heading = HEADING.exec(line)
  if (heading !== null) return [{ kind: 'heading', gap, inline: parseInline(heading[2] ?? '') }, i + 1]
  if (RULE.test(line)) return [{ kind: 'rule', gap }, i + 1]
  if (QUOTE.test(line)) {
    const inner: string[] = []
    let j = i
    while (j < lines.length && QUOTE.test(lines[j] ?? '')) {
      inner.push((lines[j] ?? '').replace(QUOTE, ''))
      j += 1
    }
    return [{ kind: 'quote', gap, blocks: parseLines(inner) }, j]
  }
  if (ITEM.test(line)) return parseList(lines, i, gap)
  const next = lines[i + 1]
  if (line.includes('|') && next !== undefined && TABLE_DELIMITER.test(next) && next.includes('-')) {
    return parseTable(lines, i, gap)
  }
  const paragraph: (readonly Inline[])[] = []
  let j = i
  while (j < lines.length) {
    const current = lines[j] ?? ''
    if (blank(current) || (j > i && startsBlock(current, lines[j + 1]))) break
    paragraph.push(parseInline(current.trim()))
    j += 1
  }
  return [{ kind: 'paragraph', gap, lines: paragraph }, j]
}

function parseFence(
  lines: readonly string[],
  i: number,
  gap: boolean,
  open: RegExpExecArray,
): [Block, number] {
  const indent = (open[1] ?? '').length
  const marker = open[2] ?? '```'
  const close = new RegExp(`^ {0,3}${marker[0] === '`' ? '`' : '~'}{${marker.length},}[ \\t]*$`)
  const body: string[] = []
  let j = i + 1
  while (j < lines.length && !close.test(lines[j] ?? '')) {
    const raw = lines[j] ?? ''
    // Up to the opener's indent is layout, not code.
    body.push(raw.slice(Math.min(indent, indentOf(raw))))
    j += 1
  }
  return [{ kind: 'code', gap, lang: open[3] ?? '', lines: body }, Math.min(j + 1, lines.length)]
}

function parseList(lines: readonly string[], i: number, gap: boolean): [Block, number] {
  const items: ListItem[] = []
  let j = i
  const first = ITEM.exec(lines[i] ?? '')
  const ordered = first !== null && /\d/.test(first[2] ?? '')
  while (j < lines.length) {
    const match = ITEM.exec(lines[j] ?? '')
    if (match === null || /\d/.test(match[2] ?? '') !== ordered) break
    const lead = (match[1] ?? '').length
    const content = lead + (match[2] ?? '').length + Math.max(1, Math.min((match[3] ?? '').length, 4))
    const body: string[] = [match[4] ?? '']
    j += 1
    while (j < lines.length) {
      const current = lines[j] ?? ''
      if (blank(current)) {
        let k = j
        while (k < lines.length && blank(lines[k] ?? '')) k += 1
        if (k < lines.length && indentOf(lines[k] ?? '') >= content) {
          for (; j < k; j += 1) body.push('')
          continue
        }
        break
      }
      if (indentOf(current) >= content) body.push(current.slice(content))
      else if (!startsBlock(current, lines[j + 1]) && !blank(body[body.length - 1] ?? ''))
        body.push(current.trimStart())
      else break
      j += 1
    }
    items.push(listItem(match[2] ?? '-', body))
  }
  return [{ kind: 'list', gap, items }, j]
}

function listItem(marker: string, body: string[]): ListItem {
  const task = /^\[([ xX])\][ \t]+/.exec(body[0] ?? '')
  if (task !== null) body[0] = (body[0] ?? '').slice(task[0].length)
  return {
    marker: /\d/.test(marker) ? `${marker.slice(0, -1)}.` : '•',
    task: task === null ? null : task[1] === ' ' ? 'open' : 'done',
    blocks: parseLines(body),
  }
}

function cellsOf(row: string): (readonly Inline[])[] {
  let text = row.trim()
  if (text.startsWith('|')) text = text.slice(1)
  if (text.endsWith('|') && !text.endsWith('\\|')) text = text.slice(0, -1)
  // Split on pipes outside code spans.
  const cells: string[] = []
  let current = ''
  let ticks = 0
  for (let k = 0; k < text.length; k++) {
    const ch = text[k] ?? ''
    if (ch === '`') ticks ^= 1
    if (ch === '|' && ticks === 0 && text[k - 1] !== '\\') {
      cells.push(current)
      current = ''
    } else current += ch
  }
  cells.push(current)
  return cells.map(c => parseInline(c.trim()))
}

function parseTable(lines: readonly string[], i: number, gap: boolean): [Block, number] {
  const header = cellsOf(lines[i] ?? '')
  const rows: (readonly Inline[])[][] = []
  let j = i + 2
  while (j < lines.length && !blank(lines[j] ?? '') && (lines[j] ?? '').includes('|')) {
    rows.push(cellsOf(lines[j] ?? ''))
    j += 1
  }
  return [{ kind: 'table', gap, header, rows }, j]
}

// ---- inline ------------------------------------------------------------------------------------

type Token =
  | { readonly t: 'text'; readonly text: string }
  | { readonly t: 'code'; readonly text: string }
  | { readonly t: 'link'; readonly inner: readonly Inline[]; readonly href: string }
  | {
      readonly t: 'delim'
      readonly char: string
      readonly count: number
      readonly open: boolean
      readonly close: boolean
    }

const PUNCTUATION = /[!-/:-@[-`{-~]/

function tokenize(text: string): Token[] {
  const out: Token[] = []
  let plain = ''
  const flush = (): void => {
    if (plain !== '') out.push({ t: 'text', text: plain })
    plain = ''
  }
  let k = 0
  while (k < text.length) {
    const ch = text[k] ?? ''
    if (ch === '\\' && PUNCTUATION.test(text[k + 1] ?? '')) {
      plain += text[k + 1]
      k += 2
      continue
    }
    if (ch === '`') {
      let run = 1
      while (text[k + run] === '`') run += 1
      const end = closingRun(text, k + run, run)
      if (end >= 0) {
        flush()
        out.push({ t: 'code', text: text.slice(k + run, end) })
        k = end + run
      } else {
        plain += '`'.repeat(run)
        k += run
      }
      continue
    }
    if (ch === '[') {
      const link = /^\[([^\]]*)\]\(([^\s)]+)\)/.exec(text.slice(k))
      if (link !== null && !hasOpenTicks(link[1] ?? '')) {
        flush()
        out.push({ t: 'link', inner: parseInline(link[1] ?? ''), href: link[2] ?? '' })
        k += link[0].length
        continue
      }
    }
    if (ch === '<') {
      const auto = /^<(https?:\/\/[^\s>]+)>/.exec(text.slice(k))
      if (auto !== null) {
        flush()
        out.push({ t: 'link', inner: [{ text: auto[1] ?? '' }], href: auto[1] ?? '' })
        k += auto[0].length
        continue
      }
    }
    if (ch === '*' || ch === '_' || (ch === '~' && text[k + 1] === '~')) {
      let run = 1
      while (text[k + run] === ch) run += 1
      const before = text[k - 1] ?? ' '
      const after = text[k + run] ?? ' '
      const intraword = /\w/.test(before) && /\w/.test(after)
      const open = !/\s/.test(after) && !(ch === '_' && intraword)
      const close = !/\s/.test(before) && !(ch === '_' && intraword)
      if (open || close) {
        flush()
        out.push({ t: 'delim', char: ch, count: run, open, close })
        k += run
        continue
      }
    }
    plain += ch
    k += 1
  }
  flush()
  return out
}

/** Where the backtick run of exactly `run` ticks that closes a code span starts, or -1. */
function closingRun(text: string, from: number, run: number): number {
  let k = from
  while (k < text.length) {
    if (text[k] === '`') {
      let length = 1
      while (text[k + length] === '`') length += 1
      if (length === run) return k
      k += length
    } else k += 1
  }
  return -1
}

function hasOpenTicks(text: string): boolean {
  return (text.match(/`/g)?.length ?? 0) % 2 === 1
}

interface Marks {
  bold: boolean
  italic: boolean
  strike: boolean
}

export function parseInline(text: string): Inline[] {
  const tokens = tokenize(text)
  // Pair delimiters: each closer takes the nearest open opener with the same character and count.
  const pairs = new Map<number, number>()
  const stack: number[] = []
  tokens.forEach((token, index) => {
    if (token.t !== 'delim') return
    if (token.close) {
      for (let s = stack.length - 1; s >= 0; s--) {
        const opener = tokens[stack[s] ?? -1]
        if (opener?.t === 'delim' && opener.char === token.char && opener.count === token.count) {
          pairs.set(stack[s] ?? -1, index)
          pairs.set(index, stack[s] ?? -1)
          stack.splice(s)
          return
        }
      }
    }
    if (token.open) stack.push(index)
  })
  const out: Inline[] = []
  const marks: Marks = { bold: false, italic: false, strike: false }
  const push = (inline: Inline): void => {
    out.push({
      ...inline,
      ...(marks.bold || inline.bold ? { bold: true } : {}),
      ...(marks.italic || inline.italic ? { italic: true } : {}),
      ...(marks.strike || inline.strike ? { strike: true } : {}),
    })
  }
  tokens.forEach((token, index) => {
    if (token.t === 'text') push({ text: token.text })
    else if (token.t === 'code') push({ text: token.text, code: true })
    else if (token.t === 'link') for (const inner of token.inner) push({ ...inner, href: token.href })
    else if (!pairs.has(index)) push({ text: token.char.repeat(token.count) })
    else {
      const opening = (pairs.get(index) ?? 0) > index
      if (token.char === '~') marks.strike = opening
      else {
        if (token.count >= 2) marks.bold = opening
        if (token.count !== 2) marks.italic = opening
      }
    }
  })
  return out
}

// ---- render ------------------------------------------------------------------------------------

interface Rendered {
  readonly first: readonly Span[]
  readonly rest: readonly Span[]
  readonly body: readonly Span[]
  /** Code and tables use the full width; prose wraps at the reading measure. */
  readonly wide?: boolean
}

function inlineSpans(inline: readonly Inline[], theme: Theme, base: Style): Span[] {
  return inline.map(part => {
    if (part.code) return { text: part.text, style: { ...base, fg: theme.accent, code: true } }
    const style: Style = {
      ...base,
      ...(part.bold ? { bold: true } : {}),
      ...(part.italic ? { italic: true } : {}),
      ...(part.strike ? { strike: true } : {}),
      ...(part.href !== undefined ? { fg: theme.accent, underline: true, link: part.href } : {}),
    }
    return { text: part.text, style }
  })
}

const pad = (n: number): Span => ({ text: ' '.repeat(n), style: {} })

function blockLines(block: Block, theme: Theme): Rendered[] {
  const text: Style = { fg: theme.text }
  switch (block.kind) {
    case 'heading':
      return [
        { first: [], rest: [], body: inlineSpans(block.inline, theme, { fg: theme.accent, bold: true }) },
      ]
    case 'paragraph':
      return block.lines.map(line => ({ first: [], rest: [], body: inlineSpans(line, theme, text) }))
    case 'rule':
      return [{ first: [], rest: [], body: [{ text: '─'.repeat(36), style: { fg: theme.muted } }] }]
    case 'code': {
      const label: Rendered[] =
        block.lang !== '' && block.lang !== 'diff'
          ? [
              {
                first: [pad(2)],
                rest: [pad(2)],
                body: [{ text: `─ ${block.lang}`, style: { fg: theme.muted } }],
              },
            ]
          : []
      return [
        ...label,
        ...block.lines.map(line => ({
          first: [pad(2)],
          rest: [pad(2)],
          body: highlight(line, block.lang, theme),
          wide: true,
        })),
      ]
    }
    case 'quote':
      return blocksLines(block.blocks, theme).map(r => ({
        first: [{ text: '│ ', style: { fg: theme.muted } }, ...r.first],
        rest: [{ text: '│ ', style: { fg: theme.muted } }, ...r.rest],
        body: r.body.map(s => (s.style.code ? s : { text: s.text, style: { ...s.style, fg: theme.muted } })),
      }))
    case 'list':
      return block.items.flatMap(item => {
        const glyph = item.task === null ? item.marker : item.task === 'done' ? '☑' : '☐'
        const marker: Span = { text: `${glyph} `, style: { fg: theme.muted } }
        const hang = pad(textWidth(marker.text))
        const inner = blocksLines(item.blocks, theme, true)
        if (inner.length === 0) return [{ first: [marker], rest: [hang], body: [] }]
        return inner.map((r, n) => ({
          first: n === 0 ? [marker, ...r.first] : [hang, ...r.first],
          // The item's own text wraps back to the marker's column, as main draws it.
          rest: n === 0 ? [...r.rest] : [hang, ...r.rest],
          body: r.body,
        }))
      })
    case 'table':
      return tableLines(block, theme)
  }
}

function tableLines(block: Extract<Block, { kind: 'table' }>, theme: Theme): Rendered[] {
  const columns = Math.max(block.header.length, ...block.rows.map(r => r.length))
  const widths = Array.from({ length: columns }, (_, c) =>
    Math.max(
      ...[block.header, ...block.rows].map(row => textWidth((row[c] ?? []).map(p => p.text).join(''))),
    ),
  )
  const row = (cells: readonly (readonly Inline[])[], base: Style): Span[] => {
    const spans: Span[] = []
    for (let c = 0; c < columns; c++) {
      const cell = cells[c] ?? []
      if (c > 0) spans.push({ text: '  ', style: base })
      spans.push(...inlineSpans(cell, theme, base))
      const used = textWidth(cell.map(p => p.text).join(''))
      if (c < columns - 1 && used < (widths[c] ?? 0))
        spans.push({ text: ' '.repeat((widths[c] ?? 0) - used), style: base })
    }
    return spans
  }
  const rule: Span[] = [{ text: widths.map(w => '─'.repeat(w)).join('  '), style: { fg: theme.muted } }]
  return [
    {
      first: [pad(2)],
      rest: [pad(2)],
      body: row(block.header, { fg: theme.accent, bold: true }),
      wide: true,
    },
    { first: [pad(2)], rest: [pad(2)], body: rule, wide: true },
    ...block.rows.map(cells => ({ first: [pad(2)], rest: [pad(2)], body: row(cells, {}), wide: true })),
  ]
}

/**
 * Blocks one after another. A blank line in the source gives one blank row; outside list items a
 * change of block kind does too (list items are tight: their nested lists follow at once).
 */
function blocksLines(blocks: readonly Block[], theme: Theme, tight = false): Rendered[] {
  const out: Rendered[] = []
  blocks.forEach((block, n) => {
    const previous = blocks[n - 1]
    const kindChange =
      previous !== undefined &&
      block.kind !== previous.kind &&
      !(block.kind === 'list' && previous.kind === 'list')
    if (previous !== undefined && (block.gap || (kindChange && !tight))) {
      out.push({ first: [], rest: [], body: [] })
    }
    out.push(...blockLines(block, theme))
  })
  return out
}

/** Prose wraps at this many cells at most: a 190-column line of prose is unreadable (designer SPEC §4.1). */
export const MEASURE = 100

/**
 * A reply as lines at most `width` cells wide (prefixes such as list markers included); prose at most
 * `MEASURE`, code blocks and tables the full width.
 */
export function renderMarkdown(source: string, theme: Theme, width: number, measure = MEASURE): Line[] {
  const out: Line[] = []
  for (const r of blocksLines(parse(source), theme)) {
    const first = textWidth(r.first.map(s => s.text).join(''))
    const room = r.wide === true ? width : Math.min(width, measure)
    // main's markdown wraps its own lines: no space carried over an edge (resize/01).
    const wrapped = wrap(r.body, Math.max(1, room - first), { edgeSpace: false })
    wrapped.forEach((w, n) => out.push([...(n === 0 ? r.first : r.rest), ...w.spans]))
  }
  return out
}
