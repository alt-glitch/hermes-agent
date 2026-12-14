/**
 * What part of the transcript is on screen. The position is an anchor (a message and a row inside
 * it) or the bottom, never a line number: when an older page arrives above, or a message above is
 * laid out for the first time, nothing on screen moves. Only messages the viewport passes over are
 * laid out; their rows are cached by (message, width, options, revision) for a bounded number.
 */

import type { MessageId, Process, ToolCallId } from '@hermes/wire'
import type { Finished } from '../state/session'
import type { Line } from '../text/styled'
import { ended } from '../views/turn'
import {
  BlockCache,
  messageRows,
  type Delegated,
  type LayoutOptions,
  type ToolCall,
  type ToolLive,
} from './layout'
import type { TranscriptStore } from './store'

export type Anchor =
  | { readonly kind: 'bottom' }
  | { readonly kind: 'at'; readonly id: MessageId; readonly row: number }

export interface Window {
  /** `height` rows: the transcript's, padded with empty rows at the top when it is shorter. */
  readonly rows: readonly Line[]
  /** How many of `rows` are the transcript's (the rest are the padding). */
  readonly content: number
  /** Rows of the transcript below the window (0 at the bottom). */
  readonly below: boolean
  /** The anchor is within a screen of the oldest loaded message and older ones exist. */
  readonly wantsOlder: boolean
}

interface Cached {
  readonly key: string
  readonly rows: readonly Line[]
}

const CACHE = 400

export class Viewport {
  anchor: Anchor = { kind: 'bottom' }
  /** The oldest message the window shows: inline mode moves it past the rows already printed into the terminal's
   * own scrollback (`run/inline.ts`). */
  floor = 0
  private readonly cache = new Map<MessageId, Cached>()
  private readonly blocks = new BlockCache()

  constructor(
    private readonly store: TranscriptStore,
    private readonly live: {
      readonly tool: (call: ToolCallId) => ToolLive | undefined
      readonly calls: (message: MessageId) => readonly ToolCall[]
      readonly delegated: (call: ToolCallId) => Delegated | undefined
      /** How the turn this message closed ended (its last row), when known. */
      readonly ended?: (message: MessageId) => Finished | undefined
      readonly background?: (
        call: ToolCall,
      ) => { readonly process: Process; readonly now: number } | undefined
    },
  ) {}

  /** The rows of message `index`, gap included, laid out once per (width, options, revision). */
  rowsOf(index: number, o: LayoutOptions, optionsKey: string): readonly Line[] {
    const id = this.store.idAt(index)
    if (id === undefined) return []
    const live = this.store.liveOf(id)
    const message = this.store.body(id) ?? null
    const calls = this.live.calls(id)
    const results = message?.parts.some(p => p.kind === 'tool_call')
      ? this.store.resultsAfter(index)
      : undefined
    const active = new Map<ToolCallId, ToolLive>()
    const tools = calls.map(({ call }) => {
      const t = this.live.tool(call)
      if (t === undefined) return ''
      active.set(call, t)
      // A running call's row changes with its spinner (4 frames a second) and its clock.
      const frame = t.state === 'running' ? Math.floor((t.now ?? 0) * 4) : ''
      return `${t.state}:${t.end ?? ''}:${t.asking === true ? 1 : 0}${t.expired === true ? 'x' : ''}:${t.progress.length}:${frame}`
    })
    const made = new Map<ToolCallId, Delegated>()
    for (const call of [
      ...calls.map(c => c.call),
      ...(message?.parts ?? []).flatMap(p => (p.kind === 'tool_call' ? [p.call] : [])),
    ]) {
      const d = this.live.delegated(call)
      if (d !== undefined && !made.has(call)) {
        made.set(call, d)
        tools.push(treeKey(d))
      }
    }
    const started = new Map<ToolCallId, { readonly process: Process; readonly now: number }>()
    for (const c of [...calls, ...(message?.parts ?? []).flatMap(p => (p.kind === 'tool_call' ? [p] : []))]) {
      const bg = started.has(c.call) ? undefined : this.live.background?.(c)
      if (bg === undefined) continue
      started.set(c.call, bg)
      const p = bg.process
      const ticking = p.state.kind === 'running' ? Math.floor(bg.now * 4) : ''
      tools.push(`${p.id}:${p.state.kind}:${ticking}:${p.output.seen}:${p.watch.hits}`)
    }
    const end = this.live.ended?.(id)
    const key = `${o.width}|${optionsKey}|${live?.revision ?? -1}|${o.expanded.has(id) ? 1 : 0}|${message ? this.store.stub(id)?.revision : -1}|${tools.join(',')}|${results?.key ?? ''}|${end === undefined ? '' : 'end'}`
    const hit = this.cache.get(id)
    if (hit !== undefined && hit.key === key) {
      this.cache.delete(id)
      this.cache.set(id, hit)
      return hit.rows
    }
    const body = messageRows(
      {
        message,
        live: live === undefined ? null : { text: live.text, reasoning: live.reasoning },
        result: call => results?.parts.get(call),
        tool: call => active.get(call),
        delegated: call => made.get(call),
        background: call => started.get(call.call),
        calls,
      },
      o,
      this.blocks,
    )
    const stub = this.store.stub(id)
    const placeholder = message === null && live === undefined && stub !== undefined && !stub.folded
    const rows: Line[] = placeholder ? estimateRows(stub.shown, o.width) : [...body]
    // The turn this message closed: its end is its last row (SPEC §7.2), whatever the message drew.
    if (end !== undefined && !placeholder)
      rows.push([{ text: '  ', style: { noSelect: true } }, ...ended(end, o.theme)])
    if (rows.length > 0 && this.gapBefore(index, o)) rows.unshift([])
    if (!placeholder) {
      this.cache.set(id, { key, rows })
      if (this.cache.size > CACHE) this.cache.delete(this.cache.keys().next().value ?? id)
    }
    return rows
  }

  private gapBefore(index: number, o: LayoutOptions): boolean {
    if (index === 0) return false
    const role = this.roleAt(index)
    if (o.density === 'compact') return role === 'user'
    if (role === 'user' || this.roleAt(index - 1) === 'user') return true
    const id = this.store.idAt(index)
    const body = id === undefined ? undefined : this.store.body(id)
    return role === 'assistant' && (body?.parts.some(p => p.kind === 'text' && p.text !== '') ?? false)
  }

  private roleAt(index: number): string | undefined {
    const id = this.store.idAt(index)
    return id === undefined ? undefined : this.store.stub(id)?.role
  }

  /** The rows on screen for a viewport `height` rows tall. */
  window(height: number, o: LayoutOptions, optionsKey: string): Window {
    const count = this.store.count
    let rows: Line[] = []
    let topIndex = count
    if (this.anchor.kind === 'bottom') {
      const chunks: (readonly Line[])[] = []
      let filled = 0
      for (let i = count - 1; i >= this.floor && filled < height; i--) {
        const r = this.rowsOf(i, o, optionsKey)
        const part = r.slice(Math.max(0, r.length - (height - filled)))
        chunks.push(part)
        filled += part.length
        topIndex = i
      }
      rows = chunks.toReversed().flat()
    } else {
      let i = this.store.indexOf(this.anchor.id)
      if (i < this.floor) {
        this.anchor = { kind: 'bottom' }
        return this.window(height, o, optionsKey)
      }
      topIndex = i
      let skip = this.anchor.row
      for (; i < count && rows.length < height; i++) {
        const r = this.rowsOf(i, o, optionsKey)
        rows.push(...r.slice(skip, skip + height - rows.length))
        skip = 0
      }
      if (rows.length < height) {
        // reached the end: the window sticks to the bottom
        this.anchor = { kind: 'bottom' }
        return this.window(height, o, optionsKey)
      }
    }
    const content = rows.length
    while (rows.length < height) rows.unshift([])
    return {
      rows,
      content,
      below: this.anchor.kind !== 'bottom',
      wantsOlder: this.store.more && topIndex < 50,
    }
  }

  /** Move by `delta` rows; positive is towards older messages. */
  scroll(delta: number, height: number, o: LayoutOptions, optionsKey: string): void {
    if (delta === 0) return
    let { index, row } = this.top(height, o, optionsKey)
    if (delta > 0) {
      let left = delta
      while (left > 0) {
        if (row >= left) {
          row -= left
          left = 0
          break
        }
        left -= row
        if (index === 0) {
          row = 0
          break
        }
        index--
        row = this.rowsOf(index, o, optionsKey).length
      }
    } else {
      let left = -delta
      while (left > 0 && index < this.store.count) {
        const len = this.rowsOf(index, o, optionsKey).length
        if (row + left < len) {
          row += left
          left = 0
          break
        }
        left -= len - row
        index++
        row = 0
      }
    }
    const id = this.store.idAt(index)
    this.anchor = id === undefined ? { kind: 'bottom' } : { kind: 'at', id, row }
    // a window that would run past the end sticks to the bottom
    this.window(height, o, optionsKey)
  }

  /** Jump to the oldest loaded message. */
  toTop(): void {
    const id = this.store.idAt(0)
    if (id !== undefined) this.anchor = { kind: 'at', id, row: 0 }
  }

  toBottom(): void {
    this.anchor = { kind: 'bottom' }
  }

  /** Stop following new text: the rows on screen stay where they are (a selection is being made over them). */
  hold(height: number, o: LayoutOptions, optionsKey: string): boolean {
    if (this.anchor.kind !== 'bottom') return false
    const { index, row } = this.top(height, o, optionsKey)
    const id = this.store.idAt(index)
    if (id === undefined) return false
    this.anchor = { kind: 'at', id, row }
    return true
  }

  /** Forget cached rows (theme or density changed). */
  invalidate(): void {
    this.cache.clear()
  }

  /** The message and row at the top of the screen, for a bottom anchor too. */
  private top(height: number, o: LayoutOptions, optionsKey: string): { index: number; row: number } {
    if (this.anchor.kind === 'at')
      return { index: Math.max(0, this.store.indexOf(this.anchor.id)), row: this.anchor.row }
    let need = height
    for (let i = this.store.count - 1; i >= 0; i--) {
      const len = this.rowsOf(i, o, optionsKey).length
      if (len >= need) return { index: i, row: len - need }
      need -= len
    }
    return { index: 0, row: 0 }
  }
}

/** Blank rows standing in for a message whose body is not held: as many as its text would take. */
function estimateRows(chars: number, width: number): Line[] {
  const n = Math.max(1, Math.min(40, Math.ceil(chars / Math.max(20, width - 4))))
  return Array.from({ length: n }, () => [])
}

/** What a drawn delegation depends on: each level's children and how each stands (seconds while one runs). */
function treeKey(d: Delegated): string {
  const parts: string[] = []
  let live = false
  const visit = (tree: Delegated['tree'], depth: number) => {
    parts.push(tree.id)
    for (const c of tree.children) {
      const s = c.state
      live ||= s.kind === 'running' || s.kind === 'queued'
      parts.push(s.kind === 'running' ? `r${s.activity ?? ''}${s.tools}` : s.kind)
      if (c.session !== null && depth < 3) for (const sub of d.sub(c.session)) visit(sub, depth + 1)
    }
  }
  visit(d.tree, 1)
  return `${parts.join(':')}${live ? '@' + Math.floor(d.now) : ''}`
}
