/**
 * One message as rows at one width. What is laid out is bounded by what is shown: tool results fold
 * to a few lines, a line longer than a screen is cut before it is wrapped, a long user message
 * folds. Streaming text is split into blocks at blank lines outside fences; a finished block keeps
 * its rows and only the open block is laid out again.
 */

import {
  isJsonObject,
  type Json,
  parseJson,
  type Delegation,
  type Message,
  type Process,
  type RefusedBy,
  type ToolCallId,
  type ToolEnd,
  type ToolResultPart,
} from '@hermes/wire'
import { sanitize } from '../text/sanitize'
import type { Line, Span, Style } from '../text/styled'
import { padEnd, textWidth, truncate, widthMethod } from '../text/width'
import { wrap } from '../text/wrap'
import { renderMarkdown } from '../view/markdown'
import type { Theme } from '../view/theme'
import { READING, treeHead, treeRows } from '../views/delegation'
import { duration, processRows, took } from '../views/process'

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
  /**
   * The model's reasoning (main's `display.sections.thinking`, else `display.show_reasoning`): its text
   * (`expanded`, main's default), one folded line, or nothing. `reasoningFull` (`display.reasoning_full`): a
   * settled reply's reasoning in full rather than its first `REASONING_LINES`.
   */
  readonly reasoning?: Reasoning
  readonly reasoningFull?: boolean
}

export type Reasoning = 'hidden' | 'collapsed' | 'expanded'
/** A settled reply's reasoning shows this many lines unless `display.reasoning_full` (main's recap clamp). */
export const REASONING_LINES = 10

/** `queued`: the model asked for it, an earlier call of the same step is still running. */
export type ToolState = 'queued' | 'running' | 'done' | 'error'

/** What the layout needs about a tool call that is not in the message itself (live state). */
export interface ToolLive {
  readonly state: ToolState
  readonly progress: string
  readonly seconds: number | null
  /** How it ended, once it has (`tool.finished.end`). */
  readonly end?: ToolEnd | null
  /** An approval prompt is open for this call. */
  readonly asking?: boolean
  /** Its approval closed with nobody answering. */
  readonly expired?: boolean
  /** Why a refused call did not run (core R7). */
  readonly refusedBy?: RefusedBy | null
  /** The clock the row is drawn at (Unix seconds): the spinner's frame. */
  readonly now?: number
}

/** The delegation a `delegate_task` call made, drawn under the call with the trees its children made. */
export interface Delegated {
  readonly tree: Delegation
  readonly sub: (session: string) => readonly Delegation[]
  readonly now: number
  /** The conversation's model: a child's is shown only when it differs. */
  readonly model?: string | null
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
  /** The background process a call started, with the clock to draw it at. */
  readonly background?: (call: ToolCall) => { readonly process: Process; readonly now: number } | undefined
  /** Calls the live turn started for this message (a stored message carries its own). */
  readonly calls: readonly ToolCall[]
}

const USER_FOLD = 12

const NOTICE = /^<hermes-notice ([^>\n]*)>\n([\s\S]*)\n<\/hermes-notice>\s*$/
/** The first line of a steer's body is the harness's lead to the model (`agent/turn.py` STEER_LEAD). */
const STEER_LEAD = 'A direct message from the user, delivered once at this position;'
const LEGACY_OPEN = '[OUT-OF-BAND USER MESSAGE — '
const LEGACY_CLOSE = '[/OUT-OF-BAND USER MESSAGE]'
const NOTICE_WORDS: Record<string, string> = {
  'delegation-complete': 'delegated work finished',
  'process-complete': 'a background process finished',
  'process-watch': 'a watched process printed a match',
  'process-heartbeat': 'a background process is still running',
  budget: 'the turn budget is running out',
  'budget-exhausted': 'the turn budget ran out',
  continuation: 'the reply was cut off; asked to continue',
  compaction: 'the conversation was compacted',
  'memory-recall': 'recalled memory',
  'cron-run': 'a scheduled job ran',
}

/**
 * A user row the harness wrote in its envelope (`agent/notices.py`): a steer or redirect carries the
 * user's own words after the lead line (drawn as what they typed, never the envelope); any other kind
 * is said to the model, not by the user, and is drawn as one muted line.
 */
export function harnessNotice(
  text: string,
): { readonly from: string; readonly words: string; readonly what: string } | null {
  // Sessions from before the envelope carry a steer in the old markers (`agent/turn.py` LEGACY_STEER_*).
  if (text.startsWith(LEGACY_OPEN) && text.trimEnd().endsWith(LEGACY_CLOSE)) {
    const words = text.slice(text.indexOf(']') + 1, text.trimEnd().length - LEGACY_CLOSE.length).trim()
    return { from: 'user', words, what: 'steer' }
  }
  const m = NOTICE.exec(text)
  if (m === null) return null
  const attrs = m[1] ?? ''
  const kind = /\bkind="([^"]*)"/.exec(attrs)?.[1] ?? ''
  const from = /\bfrom="([^"]*)"/.exec(attrs)?.[1] ?? 'hermes'
  const body = m[2] ?? ''
  const words = body.startsWith(STEER_LEAD) ? body.slice(body.indexOf('\n') + 1) : body
  return {
    from,
    words: body.includes('\n') || !body.startsWith(STEER_LEAD) ? words : '',
    what: NOTICE_WORDS[kind] ?? kind,
  }
}
/** `toolLines` from here on is "details: all" (Ctrl+O): tool results in full. */
export const FULL_DETAILS = 100_000

/** Ctrl+O and `/verbose details`: the next tool-result detail (folded to 3 lines, in full, hidden), and its words. */
export function nextDetails(
  toolLines: number,
  to?: 'some' | 'all' | 'none',
): { readonly toolLines: number; readonly said: string } {
  const now = toolLines === 3 ? 'some' : toolLines === 0 ? 'none' : 'all'
  const next = to ?? (now === 'some' ? 'all' : now === 'all' ? 'none' : 'some')
  const lines = { some: 3, all: FULL_DETAILS, none: 0 } as const
  const words = {
    some: 'tool results folded to 3 lines',
    all: 'tool results in full',
    none: 'tool results hidden',
  }
  return { toolLines: lines[next], said: `details: ${words[next]}` }
}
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
      const key = `${width}\u0000${widthMethod()}\u0000${theme.name}\u0000${block}`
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
export function toolPreview(args: string): string {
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
  // clarify asks `questions: [{question, choices}]`: the first question, and how many follow.
  const listed = value['questions']
  const questions: readonly Json[] = Array.isArray(listed) ? listed : []
  const first = questions[0]
  const asked = isJsonObject(first) && typeof first['question'] === 'string' ? first['question'] : ''
  if (asked !== '') return questions.length > 1 ? `${asked} (+${questions.length - 1} more)` : asked
  // Nothing worth saying beside the name: say nothing, never the name twice (designer #19, #32).
  return Object.values(value)
    .filter(v => typeof v === 'string')
    .join(' · ')
}

/**
 * What a tool's result says to a reader, never its JSON: a command's output (and error, exit code), or
 * `no output`; a clarify's answers as `question → answer` (main's `? Clarify: … → Amber`).
 */
export function resultText(content: string): string {
  const value = content.startsWith('{') ? parseJson(content) : undefined
  if (!isJsonObject(value)) return content
  const responses = value['responses']
  const answers: readonly Json[] = Array.isArray(responses) ? responses : []
  if (answers.length > 0) {
    const said = answers.flatMap(r => {
      if (!isJsonObject(r)) return []
      const q = r['question']
      const a = r['user_response']
      const status = r['status']
      // A question that took several choices answers with their list: main says them joined (clarifyAnswerText).
      const many = Array.isArray(a) ? a.filter(x => typeof x === 'string').join(', ') : ''
      const answer =
        typeof a === 'string' && a !== ''
          ? a
          : many !== ''
            ? many
            : typeof status === 'string'
              ? status
              : 'no answer'
      return typeof q === 'string' ? [`${q} → ${answer}`] : []
    })
    if (said.length > 0) return said.join('\n')
  }
  const out = value['output'] ?? value['content'] ?? value['result']
  const error = value['error']
  const code = value['exit_code']
  const parts: string[] = []
  if (typeof out === 'string' && out !== '') parts.push(out)
  if (typeof error === 'string' && error !== '') parts.push(`error: ${error}`)
  if (typeof code === 'number' && code !== 0) parts.push(`exit ${code}`)
  // A command the user let run says so in words, not as the note written for the model (SPEC §7.1).
  const note = value['approval']
  const approved =
    typeof note === 'string' && note.includes('approved by the user') ? 'approved by you' : null
  if (parts.length > 0) return [...parts, ...(approved === null ? [] : [approved])].join('\n')
  if (!('output' in value || 'exit_code' in value)) return content
  return approved === null ? 'no output' : `no output · ${approved}`
}

const SPIN = ['◐', '◓', '◑', '◒']

/**
 * Whether a result the tool returned as a success is an error in its own words (`{"error": "..."}`:
 * delegate_task's "Too many tasks"; designer R9). Drawn failed: never a green mark over an error.
 */
export function saysError(content: string): boolean {
  if (content.startsWith('error:') || content.startsWith('Error:')) return true
  const value = content.startsWith('{') ? parseJson(content) : undefined
  if (!isJsonObject(value)) return false
  const error = value['error']
  const out = value['output'] ?? value['content'] ?? value['result']
  return typeof error === 'string' && error !== '' && (out === undefined || out === '' || out === null)
}

interface Ending {
  readonly mark: string
  readonly style: Style
  readonly words: string
  readonly failed: boolean
}

/** Who or what refused a call, in at most four words (designer SPEC §0.3; `tool.finished.refused_by`). */
const REFUSED: { readonly [K in RefusedBy]: string } = {
  person: 'denied by you',
  expired: 'expired: nobody answered',
  withdrawn: 'not asked: turn ended',
  policy: 'blocked by policy',
  hard_block: 'blocked: never allowed',
  hook: 'blocked by a hook',
  arguments: 'refused: bad arguments',
  unknown_tool: 'refused: unknown tool',
}

/** Why the call was refused: as `tool.finished` said it live, else as its stored row recorded it. */
function refusal(live: ToolLive | undefined, result: ToolResultPart | undefined): RefusedBy | null {
  return live?.refusedBy ?? result?.ending?.refused_by ?? null
}

/** The one mark vocabulary (designer SPEC §0.2) for a call: how it stands or how it ended, and for how long. */
function ending(live: ToolLive | undefined, result: ToolResultPart | undefined, t: Theme): Ending {
  // A reopened conversation's call has no live clock: its stored row recorded how long it ran.
  const secs = live?.seconds ?? result?.ending?.duration_s ?? null
  const time = secs === null ? '' : took(secs)
  if ((live?.expired === true || refusal(live, result) === 'expired') && live?.state !== 'running')
    return { mark: '⊘', style: { fg: t.warn }, words: 'expired: nobody answered', failed: false }
  if (live?.asking === true)
    return { mark: '?', style: { fg: t.warn, bold: true }, words: 'waiting for your answer', failed: false }
  if (live?.state === 'queued') return { mark: '◌', style: { fg: t.muted }, words: 'queued', failed: false }
  const end = live?.end ?? result?.end ?? null
  const running = live === undefined ? result === undefined && end === null : live.state === 'running'
  if (running && live !== undefined) {
    const spin = SPIN[Math.floor((live.now ?? 0) * 4) % SPIN.length] ?? '◐'
    return { mark: spin, style: { fg: t.accent }, words: secs === null ? '' : duration(secs), failed: false }
  }
  const errorSaid = result !== undefined && !result.is_error && saysError(result.content)
  switch (end) {
    case 'refused': {
      const by = refusal(live, result)
      return { mark: '⊘', style: { fg: t.warn }, words: by === null ? 'refused' : REFUSED[by], failed: false }
    }
    case 'interrupted':
      return {
        mark: '■',
        style: { fg: t.warn },
        words: time === '' ? 'interrupted' : `interrupted · ${time}`,
        failed: false,
      }
    case 'not_run':
      return { mark: '■', style: { fg: t.warn }, words: 'not run (turn stopped)', failed: false }
    case 'failed':
      return { mark: '✗', style: { fg: t.error }, words: time, failed: true }
    case 'succeeded':
    case null: {
      const failed = errorSaid || (end === null && (live?.state === 'error' || result?.is_error === true))
      if (failed) return { mark: '✗', style: { fg: t.error }, words: time, failed: true }
      if (live === undefined && result === undefined)
        return { mark: '■', style: { fg: t.muted }, words: 'no result', failed: false }
      return { mark: '✓', style: { fg: t.ok }, words: time, failed: false }
    }
    default: {
      const _exhaustive: never = end
      return _exhaustive
    }
  }
}

/** A head row: mark, name, what it does, and the right column at most `READING` columns from the left. */
function head(
  mark: Ending | { mark: string; style: Style },
  name: string,
  what: Span,
  right: string,
  rightStyle: Style,
  o: LayoutOptions,
): Line {
  const t = o.theme
  const width = Math.min(o.width, READING)
  const lead = 4 + textWidth(name)
  const room = Math.max(0, width - lead - textWidth(right) - 3)
  const said = truncate(what.text, room)
  return [
    gutter('  '),
    { text: `${mark.mark} `, style: mark.style },
    { text: name, style: { fg: t.text, bold: true } },
    { text: ' ' + padEnd(said, room), style: what.style },
    { text: '  ' + right, style: rightStyle },
  ]
}

function toolRows(call: ToolCall, input: LayoutInput, o: LayoutOptions): Line[] {
  const t = o.theme
  const live = input.tool(call.call)
  const result = input.result(call.call)
  const made = input.delegated(call.call)
  const whole = o.expanded.has(call.call)
  if (made !== undefined) {
    // The call row IS the tree's summary: one head, the delegation's own clock, then the children.
    const h = treeHead(made.tree, made.now, t)
    const out: Line[] = [
      head(
        h,
        call.name,
        { text: ' ' + h.words, style: { fg: t.muted } },
        duration(h.seconds),
        { fg: t.muted },
        o,
      ),
    ]
    // A delegation whose children all succeeded folds to its head once its call has returned (Ctrl+O opens it).
    const folded = h.allDone && live?.state !== 'running' && !whole && o.toolLines < FULL_DETAILS
    if (!folded)
      out.push(
        ...treeRows(made.tree, {
          now: made.now,
          theme: t,
          width: o.width,
          sub: made.sub,
          perLevel: 6,
          depth: 3,
          model: made.model ?? null,
        }),
      )
    if (!whole && o.toolLines < FULL_DETAILS) return out
    return [...out, ...resultRows(result === undefined ? '' : resultText(result.content), false, whole, o)]
  }
  const e = ending(live, result, t)
  const args = sanitize(toolPreview(call.arguments)).replace(/\s+/g, ' ')
  const out: Line[] = [
    head(
      e,
      call.name,
      { text: args, style: { fg: t.muted } },
      e.words,
      { fg: e.mark === '?' ? t.warn : t.muted },
      o,
    ),
  ]
  // A call that started a background process: the process's own state under it, not the tool's words.
  const bg = input.background?.(call)
  if (bg !== undefined && !whole)
    return [...out, ...processRows(bg.process, bg.now, t, Math.min(o.width, READING), true)]
  // An expired approval's result is written for the model ("BLOCKED: … Do NOT retry"): the row says it.
  if ((live?.expired === true || refusal(live, result) === 'expired') && !whole) return out
  const body = result === undefined ? (live?.progress ?? '') : resultText(result.content)
  return [
    ...out,
    ...resultRows(body, e.failed, whole, o, call.name === 'terminal' || call.name === 'process'),
  ]
}

/** The result folded to `toolLines` lines under `⎿`; a failed call's first line in the error colour. */
function resultRows(body: string, failed: boolean, whole: boolean, o: LayoutOptions, tail = false): Line[] {
  const t = o.theme
  if (body === '' || o.toolLines <= 0) return []
  const out: Line[] = []
  const lines = sanitize(body).replace(/\n+$/, '').split('\n')
  const keep = Math.max(o.toolLines, failed ? 1 : 0)
  // A command's output is read from its end (the error, the last progress): its last lines show, after a
  // count of what is above them; anything else shows its first lines (designer #27).
  const fromEnd = tail && !failed && lines.length > keep
  const shown = whole ? lines : fromEnd ? lines.slice(-keep) : lines.slice(0, keep)
  const rail: Span = gutter('    ⎿ ', { fg: t.border })
  const cont: Span = gutter('      ', {})
  if (fromEnd && !whole)
    out.push([
      rail,
      {
        text: `${lines.length.toLocaleString('en-US')} lines · the last ${shown.length} shown`,
        style: { fg: t.muted, italic: true },
      },
    ])
  shown.forEach((l, i) => {
    const style: Style = { fg: failed && i === 0 ? t.error : t.muted }
    const rows = wrap([{ text: l.slice(0, o.width * 2), style }], Math.max(4, o.width - 6), {
      edgeSpace: false,
    })
    rows
      .slice(0, whole ? rows.length : 2)
      .forEach((w, j) => out.push([i === 0 && j === 0 && out.length === 0 ? rail : cont, ...w.spans]))
  })
  if (!fromEnd && lines.length > shown.length)
    out.push([
      cont,
      { text: `… ${lines.length - shown.length} more lines`, style: { fg: t.muted, italic: true } },
    ])
  return out
}

/** The rows of one message (no trailing gap; the viewport puts gaps between messages). */
/**
 * The model's reasoning before its reply: folded to `▸ thought · 1.2k chars` (`▸ thinking…` while it streams),
 * or its text under `∴ thinking` (main Ink's open thinking section, the REPL's reasoning box): in full while it
 * streams, a settled one cut at `REASONING_LINES` unless `reasoningFull` or details are in full (Ctrl+O).
 */
function reasoningRows(reasoning: string, streaming: boolean, o: LayoutOptions): Line[] {
  const t = o.theme
  const mode = o.reasoning ?? 'expanded'
  if (mode === 'hidden') return []
  const muted: Style = { fg: t.muted, italic: true }
  const size =
    reasoning.length >= 1000 ? `${(reasoning.length / 1000).toFixed(1)}k` : String(reasoning.length)
  if (mode === 'collapsed')
    return [[gutter('  '), { text: streaming ? '▸ thinking…' : `▸ thought · ${size} chars`, style: muted }]]
  const rows = wrapped(
    reasoning.trim(),
    muted,
    o.width - 2,
    gutter('  ┊ ', { fg: t.border }),
    gutter('  ┊ ', { fg: t.border }),
  )
  const whole = streaming || o.reasoningFull === true || o.toolLines >= FULL_DETAILS
  const title: Line = [gutter('  '), { text: streaming ? '∴ thinking' : '∴ thought', style: muted }]
  if (whole || rows.length <= REASONING_LINES) return [title, ...rows]
  return [
    title,
    ...rows.slice(0, REASONING_LINES),
    [
      gutter('  ┊ ', { fg: t.border }),
      { text: `… ${rows.length - REASONING_LINES} more lines · ctrl+o`, style: muted },
    ],
  ]
}

export function messageRows(input: LayoutInput, o: LayoutOptions, cache: BlockCache): Line[] {
  const t = o.theme
  const m = input.message
  const out: Line[] = []
  if (m !== null && (m.display_kind === 'hidden' || m.role === 'tool')) return out
  if (m !== null && m.role === 'user') {
    const raw = m.parts
      .map(p => (p.kind === 'text' ? p.text : p.kind === 'attachment' ? `[${p.name}]` : ''))
      .join('')
    const notice = harnessNotice(raw)
    if (notice !== null && notice.from !== 'user')
      return [
        [
          gutter('· ', { fg: t.muted }),
          { text: `told the model: ${notice.what}`, style: { fg: t.muted, italic: true } },
        ],
      ]
    const text = notice === null ? raw : notice.words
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
  if (reasoning !== '' && !o.focus)
    out.push(...reasoningRows(reasoning, input.live !== null && text === '', o))
  if (text !== '') {
    const md = cache.markdown(text, t, Math.max(8, o.width - 2))
    for (const line of md) out.push([gutter('  '), ...line])
  }
  const stored = (m?.parts ?? []).filter(p => p.kind === 'tool_call')
  const seen = new Set(stored.map(p => p.call))
  if (o.focus) return out
  const calls: ToolCall[] = [...stored, ...input.calls.filter(c => !seen.has(c.call))]
  out.push(...callRows(calls, input, o))
  return out
}

/** Calls of one tool past which settled successes fold into one row, and running calls shown before `+N more`. */
const FOLD_AT = 3
const RUNNING_SHOWN = 8

/**
 * A step's calls (designer SPEC §7.1): settled successes of the same tool fold into one row
 * (`✓ terminal ×12  echo step 0 … echo step 11  3.1s`) once there are `FOLD_AT` of them; a failed,
 * refused or running call is never folded, and past `RUNNING_SHOWN` running calls the rest are counted.
 * Ctrl+O (details in full) or opening a call shows every row.
 */
function callRows(calls: readonly ToolCall[], input: LayoutInput, o: LayoutOptions): Line[] {
  const t = o.theme
  if (o.toolLines >= FULL_DETAILS || calls.length < FOLD_AT) return calls.flatMap(c => toolRows(c, input, o))
  const settledOk = (c: ToolCall): boolean => {
    if (
      o.expanded.has(c.call) ||
      input.delegated(c.call) !== undefined ||
      input.background?.(c) !== undefined
    )
      return false
    const e = ending(input.tool(c.call), input.result(c.call), t)
    return e.mark === '✓'
  }
  const folding = new Map<string, ToolCall[]>()
  for (const c of calls) if (settledOk(c)) folding.set(c.name, [...(folding.get(c.name) ?? []), c])
  for (const [name, list] of folding) if (list.length < FOLD_AT) folding.delete(name)
  const out: Line[] = []
  const placed = new Set<string>()
  let running = 0
  let hidden = 0
  let queued = 0
  let waiting = 0
  for (const c of calls) {
    const group = folding.get(c.name)
    if (group?.includes(c)) {
      if (placed.has(c.name)) continue
      placed.add(c.name)
      const secs = group.reduce((n, g) => n + (input.tool(g.call)?.seconds ?? 0), 0)
      const first = sanitize(toolPreview(c.arguments)).replace(/\s+/g, ' ')
      const last = group.at(-1)
      const end = last === undefined ? '' : sanitize(toolPreview(last.arguments)).replace(/\s+/g, ' ')
      out.push(
        head(
          { mark: '✓', style: { fg: t.ok } },
          `${c.name} ×${group.length}`,
          { text: `${first} … ${end}`, style: { fg: t.muted } },
          secs > 0 ? took(secs) : '',
          { fg: t.muted },
          o,
        ),
      )
      continue
    }
    const state = input.tool(c.call)?.state
    if (state === 'running' && ++running > RUNNING_SHOWN) {
      hidden++
      continue
    }
    if (state === 'queued' && ++queued > RUNNING_SHOWN) {
      waiting++
      continue
    }
    out.push(...toolRows(c, input, o))
  }
  if (hidden > 0) out.push([gutter('  '), { text: `◐ +${hidden} more running`, style: { fg: t.accent } }])
  if (waiting > 0) out.push([gutter('  '), { text: `◌ +${waiting} more queued`, style: { fg: t.muted } }])
  return out
}
