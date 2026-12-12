/**
 * Transcript rows as lines (`INVENTORY.md` §3): `❯ prompt` with a `───` separator before every
 * prompt but the first, `┊  reply` in markdown, the tool-call panel, the thinking row, notes.
 * Everything is derived from the transcript store's rows; a row's lines are cached by its content
 * and the width, so a stream re-lays out only the reply that grows.
 */

import type { Row, ToolCall } from '@hermes/terminal-model/transcript'
import type { Line, Span, Style } from '../text/styled'
import { textWidth } from '../text/width'
import { wrap } from '../text/wrap'
import { panel } from './help'
import { renderMarkdown } from './markdown'
import type { Theme } from './theme'
import { argumentTokens, duration, toolLabel } from './tools'

export interface RowContext {
  readonly theme: Theme
  /** Content width: the transcript area minus its padding. */
  readonly width: number
  readonly now: number
  readonly showReasoning: boolean
  /** Braille frame for running tools. */
  readonly spinner: string
}

const SPINNER = '⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏'

export function spinnerFrame(now: number): string {
  return SPINNER[Math.floor(now / 80) % SPINNER.length] ?? '⠋'
}

const s = (text: string, style: Style = {}): Span => ({ text, style })

/** Lines behind a gutter: `first` on the first line, its width in blanks after; none of it is copied. */
function gutter(first: Span[], _width: number, body: Line[]): Line[] {
  const marked = first.map(span => ({ text: span.text, style: { ...span.style, noSelect: true } }))
  const pad = s(' '.repeat(textWidth(first.map(x => x.text).join(''))), { noSelect: true })
  return body.map((line, i) => [...(i === 0 ? marked : [pad]), ...line])
}

/** A prompt: `───` before it unless it is the first, `❯ text`, and a fold line per paste it carried. */
function promptLines(text: string, pastes: readonly string[], ctx: RowContext, first: boolean): Line[] {
  const t = ctx.theme
  const body = text
    .split('\n')
    .flatMap(line => wrap([s(line, { fg: t.label })], Math.max(20, ctx.width - 2)).map(w => w.spans.slice()))
  pastes.forEach((paste, i) => {
    const lines = paste.split('\n').length
    body.push([
      s(`▸ Pasted text #${i + 1}`, { fg: t.accent, bold: true }),
      s(` ${lines} lines · click or Ctrl+P to show`, { fg: t.muted }),
    ])
  })
  const lines = gutter([s(`${t.promptGlyph} `, { fg: t.label, bold: true })], ctx.width, body)
  const separator: Line[] = first ? [] : [[], [s('───', { fg: t.border })]]
  return [...separator, [], ...lines, []]
}

function userLines(row: Extract<Row, { kind: 'user' }>, ctx: RowContext, first: boolean): Line[] {
  return promptLines(row.display ?? row.text, row.pastes, ctx, first)
}

/** A clarify answered here, as main records it: a folded `Clarify("N questions")` call, then the answers as a prompt. */
function clarifyLines(row: Extract<Row, { kind: 'note' }>, ctx: RowContext, first: boolean): Line[] {
  const t = ctx.theme
  const rail: Style = { fg: t.muted, dim: true }
  const count = row.text.split('\n').length
  return [
    [s('└─ ', rail), s('▾ ', { fg: t.accent, dim: true }), s('Tool calls (1)', rail)],
    [
      s('  └─ ', rail),
      s('● ', { fg: t.accent }),
      s(`Clarify("${count} question${count === 1 ? '' : 's'}")`, { fg: t.text }),
    ],
    ...promptLines(row.text, [], ctx, first),
  ]
}

function toolPanel(tools: readonly ToolCall[], ctx: RowContext): Line[] {
  const t = ctx.theme
  const rail: Style = { fg: t.muted, dim: true }
  const done = tools.every(tool => tool.status !== 'running')
  const tokens = tools.reduce((n, tool) => n + argumentTokens(tool.args), 0)
  const header: Line = [
    s('└─ ', rail),
    s('▾ ', { fg: t.accent, dim: true }),
    s(`Tool calls (${tools.length})`, rail),
    ...(done ? [s('  '), s(`~${tokens} tokens`, { fg: t.toolSummary, dim: true })] : []),
  ]
  const rows: Line[] = tools.map((tool, i) => {
    const elapsed = (tool.finishedAt ?? ctx.now) - tool.startedAt
    const label = toolLabel(tool.name, tool.args)
    const running = tool.status === 'running'
    const last = i === tools.length - 1
    return [
      s(last ? '  └─ ' : '  ├─ ', rail),
      s('● ', { fg: t.accent }),
      ...(running ? [s(`${ctx.spinner} `, { fg: t.accent })] : []),
      s(label, { fg: tool.status === 'error' ? t.error : t.text }),
      s(` (${duration(elapsed)})`, { fg: t.toolSummary, dim: true }),
    ]
  })
  return [header, ...rows]
}

function thinkingLines(row: Extract<Row, { kind: 'assistant' }>, ctx: RowContext): Line[] {
  const t = ctx.theme
  const tokens = Math.floor(([...row.reasoning].length + 3) / 4)
  const live = !row.stored
  return [
    [
      s('└─ ', { fg: t.muted, dim: true }),
      s(live ? '▾ ' : '▸ ', { fg: t.accent }),
      s('Thinking', live ? { fg: t.text, bold: true } : { fg: t.muted, dim: true }),
      s('  '),
      s(`~${tokens} tokens`, { fg: t.muted, dim: true }),
    ],
  ]
}

function assistantLines(row: Extract<Row, { kind: 'assistant' }>, ctx: RowContext, gap: boolean): Line[] {
  const t = ctx.theme
  const out: Line[] = []
  const text = row.text.replace(/^\n+/, '')
  if (ctx.showReasoning && row.reasoning.trim() !== '') out.push(...thinkingLines(row, ctx))
  if (row.tools.length > 0) out.push(...toolPanel(row.tools, ctx))
  if (text.trim() !== '' || row.interrupted) {
    if (out.length > 0) out.push([])
    const body = text.trim() === '' ? [] : renderMarkdown(text.trimEnd(), t, Math.max(20, ctx.width - 3))
    if (row.interrupted)
      body.push(...(body.length > 0 ? [[]] : []), [s('[interrupted]', { fg: t.text, italic: true })])
    out.push(...gutter([s(t.toolGlyph, { fg: t.border }), s('  ')], ctx.width, body))
    if (body.length > 0 && text.trim() === '')
      out[out.length - 1] = [s('   '), ...(out[out.length - 1] ?? []).slice(1)]
  }
  if (out.length > 0 && gap) out.unshift([])
  return out
}

function noteLines(row: Extract<Row, { kind: 'note' }>, ctx: RowContext, gap: boolean): Line[] {
  const t = ctx.theme
  if (row.tone === 'panel')
    return [...(gap ? [[]] : []), ...panel(t, row.text, row.sections ?? [], ctx.width)]
  if (row.tone === 'failure') {
    const body = renderMarkdown(row.text, t, Math.max(20, ctx.width - 3))
    return [...(gap ? [[]] : []), ...gutter([s(t.toolGlyph, { fg: t.border }), s('  ')], ctx.width, body)]
  }
  const color =
    row.tone === 'error' ? t.error : row.tone === 'warn' ? t.warn : row.tone === 'slash' ? t.muted : null
  const body = row.text
    .split('\n')
    .flatMap(line =>
      wrap([s(line, color === null ? {} : { fg: color })], Math.max(20, ctx.width - 3)).map(w =>
        w.spans.slice(),
      ),
    )
  return [...(gap ? [[]] : []), ...gutter([s('·', { fg: t.muted }), s('  ')], ctx.width, body)]
}

/**
 * The kind of block a row starts or ends with: a tool or thinking trail, reply text, a prompt, a
 * note. A blank line separates two rows when the block kind changes between them.
 */
function groupAt(row: Row, ctx: RowContext, side: 'start' | 'end'): string {
  if (row.kind !== 'assistant') return row.kind
  const trail = row.tools.length > 0 || (ctx.showReasoning && row.reasoning.trim() !== '')
  const text = row.text.trim() !== '' || row.interrupted
  if (side === 'start') return trail ? 'trail' : 'text'
  return text ? 'text' : 'trail'
}

/** A user prompt, or the answers to a clarify recorded as one. */
function promptLike(r: Row | undefined): boolean {
  return r?.kind === 'user' || (r?.kind === 'note' && r.tone === 'clarify')
}

/** A row's lines, and whether they can still change (inline mode prints final ones once). */
export interface Block {
  readonly lines: readonly Line[]
  readonly final: boolean
}

/** A row draws its last lines: a stored reply with no tool running, or any row a later one follows. */
function settled(row: Row, last: boolean): boolean {
  if (!last) return true
  if (row.kind === 'assistant') return row.stored && row.tools.every(tool => tool.status !== 'running')
  return row.kind === 'note'
}

/** Lines of all rows, top to bottom, cached per row. */
export class RowsView {
  private cache = new Map<string, { key: string; lines: Line[] }>()

  lines(rows: readonly Row[], ctx: RowContext): Line[] {
    return this.blocks(rows, ctx).flatMap(block => block.lines)
  }

  blocks(rows: readonly Row[], ctx: RowContext): Block[] {
    const out: Block[] = []
    const next = new Map<string, { key: string; lines: Line[] }>()
    let seenUser = false
    let previous: Row | undefined
    for (const row of rows) {
      // Notes always stand apart; other rows when the kind of block changes (a prompt has its own).
      // A prompt ends with its own blank row, so what follows it (a reply, a failed turn's text, a
      // `!cmd`'s output) needs none.
      // Two replies that are both text (a turn that took in a correction) stand apart too, as main's.
      const gap =
        (row.kind === 'note' && row.tone !== 'clarify' && !promptLike(previous)) ||
        (previous !== undefined &&
          !promptLike(previous) &&
          (groupAt(previous, ctx, 'end') !== groupAt(row, ctx, 'start') ||
            (previous.kind === 'assistant' &&
              row.kind === 'assistant' &&
              groupAt(row, ctx, 'start') === 'text')))
      const key = this.keyOf(row, ctx, !seenUser, gap)
      const hit = this.cache.get(row.id)
      let lines: Line[]
      if (hit !== undefined && hit.key === key) lines = hit.lines
      else if (row.kind === 'user') lines = userLines(row, ctx, !seenUser)
      else if (row.kind === 'assistant') lines = assistantLines(row, ctx, gap)
      else if (row.tone === 'clarify') lines = clarifyLines(row, ctx, !seenUser)
      else lines = noteLines(row, ctx, gap)
      next.set(row.id, { key, lines })
      if (promptLike(row)) seenUser = true
      out.push({ lines, final: settled(row, row === rows[rows.length - 1]) })
      if (lines.length > 0) previous = row // a row that draws nothing does not separate its neighbours
    }
    this.cache = next
    return out
  }

  private keyOf(row: Row, ctx: RowContext, first: boolean, gap: boolean): string {
    const base = `${ctx.theme.name}/${ctx.theme.skin}|${ctx.width}|${first}|${gap}|${ctx.showReasoning}`
    if (row.kind !== 'assistant') return `${base}|${row.kind}|${row.text}`
    const running = row.tools.some(tool => tool.status === 'running')
    // Running tools show a clock and a spinner: their rows change with time.
    const clock = running ? `${ctx.spinner}|${Math.floor(ctx.now / 500)}` : ''
    const tools = row.tools.map(tool => `${tool.status}:${tool.finishedAt ?? ''}`).join(',')
    return `${base}|${row.text.length}|${row.text.slice(-32)}|${row.reasoning.length}|${row.stored}|${row.interrupted}|${tools}|${clock}`
  }
}
