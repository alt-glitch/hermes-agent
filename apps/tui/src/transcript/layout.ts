/**
 * One message as rows at one width. What is laid out is bounded by what is shown: tool results fold
 * to a few lines, a line longer than a screen is cut before it is wrapped, a long user message
 * folds. Streaming text is split into blocks at blank lines outside fences; a finished block keeps
 * its rows and only the open block is laid out again.
 */

import { isJsonObject, parseJson, type Message, type ToolCallId, type ToolResultPart } from '@hermes/wire'
import { sanitize } from '../text/sanitize'
import type { Line, Span, Style } from '../text/styled'
import { truncate } from '../text/width'
import { wrap } from '../text/wrap'
import { renderMarkdown } from '../view/markdown'
import type { Theme } from '../view/theme'
import { delegationRows } from '../views/delegation'
import { processRows } from '../views/process'
import { toolLine } from '../views/states'
import type { CallView, Delegation, Process } from '../views/values'

export type Density = 'comfortable' | 'compact'

export interface LayoutOptions {
  readonly width: number
  /** The clock the running marks and elapsed times are drawn at (Unix seconds). */
  readonly now: number
  readonly theme: Theme
  readonly density: Density
  /** Result lines shown under a tool call before it folds. */
  readonly toolLines: number
  /** Messages the reader opened (tool results, long user text): shown whole. */
  readonly expanded: ReadonlySet<string>
}

/** What the layout needs about a tool call that is not in its message: how it stands now and what it
 * started (its background processes, the agents it delegated to), from the session's wire values. */
export interface ToolLive {
  /** Null for a call this client did not see run (a stored one): its result row says how it ended. */
  readonly view: CallView | null
  /** What it started that has a life of its own: drawn under the call. */
  readonly processes: readonly Process[]
  readonly delegation: Delegation | null
  /** Changes whenever any of the above would draw differently (the row cache's key). */
  readonly key: string
}

export interface ToolCall {
  readonly call: ToolCallId
  readonly name: string
  readonly arguments: string
}

export interface LayoutInput {
  readonly message: Message | null
  /** Live text and reasoning for a message being written. */
  readonly live: { readonly text: string; readonly reasoning: string } | null
  readonly result: (call: ToolCallId) => ToolResultPart | undefined
  readonly tool: (call: ToolCall) => ToolLive | undefined
  /** Calls the live turn started for this message (a stored message carries its own). */
  readonly calls: readonly ToolCall[]
}

const USER_FOLD = 12
const MAX_LINE = 20 // a source line is cut at this many screen rows before wrapping

function gutter(text: string, style: Style = {}): Span {
  return { text, style: { ...style, noSelect: true } }
}

function wrapped(text: string, style: Style, width: number, first: Span, rest: Span): Line[] {
  const out: Line[] = []
  for (const raw of sanitize(text).split('\n')) {
    const line = raw.length > width * MAX_LINE ? raw.slice(0, width * MAX_LINE) : raw
    for (const w of wrap([{ text: line, style }], Math.max(4, width - 2), { edgeSpace: false }))
      out.push([out.length === 0 ? first : rest, ...w.spans])
  }
  return out
}

/** Blocks of markdown source: split at blank lines outside code fences. */
export function blocks(source: string): string[] {
  const out: string[] = []
  let current: string[] = []
  let fence = false
  for (const line of source.split('\n')) {
    if (/^\s*(```|~~~)/.test(line)) fence = !fence
    if (!fence && line.trim() === '' && current.length > 0) {
      out.push(current.join('\n'))
      current = []
      continue
    }
    current.push(line)
  }
  if (current.length > 0) out.push(current.join('\n'))
  return out
}

/** Rows per finished block, keyed by the block's text and the width. */
export class BlockCache {
  private readonly rows = new Map<string, Line[]>()
  constructor(private readonly limit = 2000) {}
  markdown(source: string, theme: Theme, width: number): Line[] {
    const out: Line[] = []
    const parts = blocks(source)
    parts.forEach((block, i) => {
      if (i > 0) out.push([])
      const open = i === parts.length - 1
      const key = `${width}\u0000${theme.name}\u0000${block}`
      let rows = open ? undefined : this.rows.get(key)
      if (rows === undefined) {
        rows = renderMarkdown(sanitize(clip(block, width)), theme, width)
        if (!open) {
          this.rows.set(key, rows)
          if (this.rows.size > this.limit) this.rows.delete(this.rows.keys().next().value ?? key)
        }
      }
      out.push(...rows)
    })
    return out
  }
}

function clip(block: string, width: number): string {
  const cap = width * MAX_LINE
  return block
    .split('\n')
    .map(l => (l.length > cap ? l.slice(0, cap) : l))
    .join('\n')
}

/** One line saying what a call does: its command, path or query, not its JSON. */
export function toolPreview(name: string, args: string): string {
  const value = parseJson(args)
  if (!isJsonObject(value)) return args.replace(/\s+/g, ' ')
  const get = (k: string): string | undefined => {
    const v = value[k]
    return typeof v === 'string' ? v : typeof v === 'number' ? String(v) : undefined
  }
  const command = get('command') ?? get('cmd')
  if (command !== undefined) return `$ ${command}`
  const path = get('path') ?? get('file') ?? get('file_path')
  const pattern = get('pattern') ?? get('query') ?? get('url')
  if (pattern !== undefined) return path === undefined ? pattern : `${pattern}  in ${path}`
  if (path !== undefined) return get('offset') === undefined ? path : `${path}:${get('offset')}`
  const strings = Object.values(value).filter(v => typeof v === 'string')
  return strings.length > 0 ? strings.join(' · ') : name
}

/** What a tool's result says to a reader: a JSON envelope's output (and error, exit code) as text. */
export function resultText(content: string): string {
  const value = content.startsWith('{') ? parseJson(content) : undefined
  if (!isJsonObject(value)) return content
  const out = value['output'] ?? value['content'] ?? value['result']
  const error = value['error']
  const code = value['exit_code']
  const parts: string[] = []
  if (typeof out === 'string' && out !== '') parts.push(out)
  if (typeof error === 'string' && error !== '') parts.push(`error: ${error}`)
  if (typeof code === 'number' && code !== 0) parts.push(`exit ${code}`)
  return parts.length > 0 ? parts.join('\n') : content
}

function toolRows(call: ToolCall, input: LayoutInput, o: LayoutOptions): Line[] {
  const t = o.theme
  const live = input.tool(call)
  const result = input.result(call.call)
  const view: CallView =
    live?.view ??
    (result === undefined
      ? { kind: 'running', seconds: null, progress: '' }
      : { kind: 'ended', end: result.is_error ? 'failed' : 'succeeded', seconds: null })
  const head = toolLine(call.name, toolPreview(call.name, call.arguments), view, o.now, t, o.width).map(
    (s, i): Span => (i === 0 ? gutter(s.text) : s),
  )
  const out: Line[] = [head]
  for (const p of live?.processes ?? []) out.push(...processRows(p, o.now, t, o.width))
  const delegation = live?.delegation ?? null
  if (delegation !== null)
    out.push(...delegationRows(delegation, { now: o.now, theme: t, width: o.width, perLevel: o.toolLines > 3 ? 1_000 : 4 }))
  const body = result === undefined ? (view.kind === 'running' ? view.progress : '') : resultText(result.content)
  if (body === '' || (live?.processes.length ?? 0) > 0 || delegation !== null) return out
  const lines = sanitize(body).split('\n')
  const whole = o.expanded.has(call.call)
  const shown = whole ? lines : lines.slice(0, o.toolLines)
  const rail: Span = gutter('    ⎿ ', { fg: t.border })
  const cont: Span = gutter('      ', {})
  shown.forEach((l, i) => {
    const rows = wrap([{ text: l.slice(0, o.width * 2), style: { fg: t.muted } }], Math.max(4, o.width - 6), {
      edgeSpace: false,
    })
    rows
      .slice(0, whole ? rows.length : 2)
      .forEach((w, j) => out.push([i === 0 && j === 0 ? rail : cont, ...w.spans]))
  })
  if (lines.length > shown.length)
    out.push([
      cont,
      { text: `… ${lines.length - shown.length} more lines`, style: { fg: t.muted, italic: true } },
    ])
  return out
}

/** The rows of one message (no trailing gap; the viewport puts gaps between messages). */
export function messageRows(input: LayoutInput, o: LayoutOptions, cache: BlockCache): Line[] {
  const t = o.theme
  const m = input.message
  const out: Line[] = []
  if (m !== null && (m.display_kind === 'hidden' || m.role === 'tool')) return out
  if (m !== null && m.role === 'user') {
    const text = m.parts
      .map(p => (p.kind === 'text' ? p.text : p.kind === 'attachment' ? `[${p.name}]` : ''))
      .join('')
    const rows = wrapped(
      text,
      { fg: t.label },
      o.width,
      gutter('❯ ', { fg: t.prompt, bold: true }),
      gutter('  '),
    )
    const whole = o.expanded.has(m.id)
    out.push(...(whole ? rows : rows.slice(0, USER_FOLD)))
    if (!whole && rows.length > USER_FOLD)
      out.push([
        gutter('  '),
        { text: `… ${rows.length - USER_FOLD} more lines`, style: { fg: t.muted, italic: true } },
      ])
    return out
  }
  if (m !== null && m.role === 'system') {
    const text = m.parts.map(p => (p.kind === 'text' ? p.text : '')).join('')
    return wrapped(text, { fg: t.muted }, o.width, gutter('· ', { fg: t.muted }), gutter('  '))
  }
  const reasoning =
    input.live?.reasoning ?? m?.parts.map(p => (p.kind === 'reasoning' ? p.text : '')).join('') ?? ''
  const text = input.live?.text ?? m?.parts.map(p => (p.kind === 'text' ? p.text : '')).join('') ?? ''
  if (reasoning !== '') {
    const tokens = Math.ceil(reasoning.length / 4)
    out.push([gutter('  '), { text: `∴ thought · ~${tokens} tokens`, style: { fg: t.muted, italic: true } }])
  }
  if (text !== '') {
    const md = cache.markdown(text, t, Math.max(8, o.width - 2))
    for (const line of md) out.push([gutter('  '), ...line])
  }
  const stored = (m?.parts ?? []).filter(p => p.kind === 'tool_call')
  const seen = new Set(stored.map(p => p.call))
  for (const p of stored) out.push(...toolRows(p, input, o))
  for (const c of input.calls) if (!seen.has(c.call)) out.push(...toolRows(c, input, o))
  return out
}
