/**
 * What part of the transcript is on screen. The position is an anchor (a message and a row inside
 * it) or the bottom, never a line number: when an older page arrives above, or a message above is
 * laid out for the first time, nothing on screen moves. Only messages the viewport passes over are
 * laid out; their rows are cached by (message, width, options, revision) for a bounded number.
 */

import type { Message, MessageId, ToolCallId } from '@hermes/wire'
import type { Line } from '../text/styled'
import { BlockCache, messageRows, type LayoutOptions, type ToolCall, type ToolLive } from './layout'
import type { TranscriptStore } from './store'

export type Anchor =
  | { readonly kind: 'bottom' }
  | { readonly kind: 'at'; readonly id: MessageId; readonly row: number }

export interface Window {
  readonly rows: readonly Line[]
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
  private readonly cache = new Map<MessageId, Cached>()
  private readonly blocks = new BlockCache()

  constructor(
    private readonly store: TranscriptStore,
    private readonly live: {
      readonly tool: (call: ToolCallId) => ToolLive | undefined
      readonly calls: (message: MessageId) => readonly ToolCall[]
    },
  ) {}

  /** The rows of message `index`, gap included, laid out once per (width, options, revision). */
  rowsOf(index: number, o: LayoutOptions, optionsKey: string): readonly Line[] {
    const id = this.store.idAt(index)
    if (id === undefined) return []
    const live = this.store.liveOf(id)
    const message = this.store.body(id) ?? null
    const calls = this.live.calls(id)
    const key = `${o.width}|${optionsKey}|${live?.revision ?? -1}|${o.expanded.has(id) ? 1 : 0}|${message === null ? 0 : 1}|${this.toolKey(message, calls)}`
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
        result: call => this.store.result(call),
        tool: call => this.live.tool(call),
        calls,
      },
      o,
      this.blocks,
    )
    const stub = this.store.stub(id)
    const placeholder = message === null && live === undefined && stub !== undefined && !stub.folded
    const rows: Line[] = placeholder ? estimateRows(stub.shown, o.width) : [...body]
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

  /** What of a message's tool calls can change after it is stored: state, result, progress, seconds. */
  private toolKey(message: Message | null, calls: readonly ToolCall[]): string {
    let key = ''
    const one = (call: ToolCallId): void => {
      const t = this.live.tool(call)
      key += `${t?.state ?? '-'}${this.store.result(call) === undefined ? '' : 'r'}${t?.progress.length ?? 0}${t?.state === 'running' ? Math.floor(t.seconds ?? 0) : ''},`
    }
    for (const p of message?.parts ?? []) if (p.kind === 'tool_call') one(p.call)
    for (const c of calls) one(c.call)
    return key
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
      for (let i = count - 1; i >= 0 && filled < height; i--) {
        const r = this.rowsOf(i, o, optionsKey)
        const part = r.slice(Math.max(0, r.length - (height - filled)))
        chunks.push(part)
        filled += part.length
        topIndex = i
      }
      rows = chunks.toReversed().flat()
    } else {
      let i = this.store.indexOf(this.anchor.id)
      if (i < 0) {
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
    while (rows.length < height) rows.unshift([])
    return {
      rows,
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
