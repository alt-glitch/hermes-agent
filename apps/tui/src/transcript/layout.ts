/**
 * One message as rows at one width. What is laid out is bounded by what is shown: tool results fold
 * to a few lines, a line longer than a screen is cut before it is wrapped, a long user message
 * folds. Streaming text is split into blocks at blank lines outside fences; a finished block keeps
 * its rows and only the open block is laid out again.
 */

import {
  isJsonObject,
  parseJson,
  type Delegation,
  type Message,
  type ToolCallId,
  type ToolEnd,
  type ToolResultPart,
} from '@hermes/wire'
import { sanitize } from '../text/sanitize'
import type { Line, Span, Style } from '../text/styled'
import { truncate } from '../text/width'
import { wrap } from '../text/wrap'
import { renderMarkdown } from '../view/markdown'
import type { Theme } from '../view/theme'
import { delegationRows } from '../views/delegation'

export type Density = 'comfortable' | 'compact'

export interface LayoutOptions {
  readonly width: number
  readonly theme: Theme
  readonly density: Density
  /** Result lines shown under a tool call before it folds. */
  readonly toolLines: number
  /** Messages the reader opened (tool results, long user text): shown whole. */
  readonly expanded: ReadonlySet<string>
  /** Focus view (main's `/verbose focus`): your prompts and the answers only; no tool rows, no reasoning. */
  readonly focus?: boolean
}

export type ToolState = 'running' | 'done' | 'error'

/** What the layout needs about a tool call that is not in the message itself (live state). */
export interface ToolLive {
  readonly state: ToolState
  readonly progress: string
  readonly seconds: number | null
}

/** The delegation a `delegate_task` call made, drawn under the call with the trees its children made. */
export interface Delegated {
  readonly tree: Delegation
  readonly sub: (session: string) => readonly Delegation[]
  readonly now: number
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
  readonly tool: (call: ToolCallId) => ToolLive | undefined
  readonly delegated: (call: ToolCallId) => Delegated | undefined
  /** Calls the live turn started for this message (a stored message carries its own). */
  readonly calls: readonly ToolCall[]
}

const USER_FOLD = 12
/** `toolLines` from here on is "details: all" (Ctrl+O): tool results in full. */
export const FULL_DETAILS = 100_000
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

const outcomeLabels = {
  succeeded: '',
  failed: '',
  refused: ' refused',
  not_run: ' not run',
  interrupted: ' interrupted',
} satisfies Record<ToolEnd, string>

function toolRows(call: ToolCall, input: LayoutInput, o: LayoutOptions): Line[] {
  const t = o.theme
  const live = input.tool(call.call)
  const result = input.result(call.call)
  const state: ToolState =
    live?.state ?? (result === undefined ? 'running' : result.is_error ? 'error' : 'done')
  const mark = state === 'running' ? '◌' : state === 'error' ? '✗' : '●'
  const markStyle: Style = { fg: state === 'error' ? t.error : state === 'running' ? t.warn : t.ok }
  const args = sanitize(toolPreview(call.name, call.arguments)).replace(/\s+/g, ' ')
  const secs = live?.seconds
  const outcome = result?.end ? outcomeLabels[result.end] : ''
  const elapsed =
    secs === null || secs === undefined ? '' : ` ${secs < 10 ? secs.toFixed(1) : Math.round(secs)}s`
  const tail = outcome + elapsed
  const head: Line = [
    gutter('  '),
    { text: `${mark} `, style: markStyle },
    { text: call.name, style: { fg: t.text, bold: true } },
    {
      text: ' ' + truncate(args, Math.max(0, o.width - call.name.length - 8 - tail.length)),
      style: { fg: t.muted },
    },
    { text: tail, style: { fg: t.muted } },
  ]
  const out: Line[] = [head]
  const made = input.delegated(call.call)
  if (made !== undefined)
    out.push(
      ...delegationRows(made.tree, {
        now: made.now,
        theme: t,
        width: o.width,
        sub: made.sub,
        perLevel: 6,
        depth: 3,
      }),
    )
  const body = result === undefined ? (live?.progress ?? '') : resultText(result.content)
  // The tree says what the call's result says (dispatched, each child's end); the raw result shows with the
  // details in full (Ctrl+O) or the call opened.
  const whole = o.expanded.has(call.call)
  if (body === '' || (made !== undefined && !whole && o.toolLines < FULL_DETAILS)) return out
  const lines = sanitize(body).split('\n')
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
  if (reasoning !== '' && !o.focus) {
    const tokens = Math.ceil(reasoning.length / 4)
    out.push([gutter('  '), { text: `∴ thought · ~${tokens} tokens`, style: { fg: t.muted, italic: true } }])
  }
  if (text !== '') {
    const md = cache.markdown(text, t, Math.max(8, o.width - 2))
    for (const line of md) out.push([gutter('  '), ...line])
  }
  const stored = (m?.parts ?? []).filter(p => p.kind === 'tool_call')
  const seen = new Set(stored.map(p => p.call))
  if (o.focus) return out
  for (const p of stored) out.push(...toolRows(p, input, o))
  for (const c of input.calls) if (!seen.has(c.call)) out.push(...toolRows(c, input, o))
  return out
}
