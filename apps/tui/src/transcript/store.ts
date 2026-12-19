/**
 * The open session's messages as the store holds them, paged through the wire, plus the live turn.
 *
 * The order of ids is known for everything loaded so far (pages arrive newest first, each oldest
 * first inside). Bodies are kept for a bounded number of messages near where the reader is; a body
 * further away is dropped and its id keeps a stub (role, a height estimate), so a 3,600-message
 * session costs the ids, not the megabytes. A dropped body comes back through `sessions.messages`
 * when the reader returns. Streaming writes text at offsets (a replayed delta changes nothing).
 */

import type { Message, MessageId, Role, ToolCallId, ToolResultPart } from '@hermes/wire'

/** What is kept of a message whose body was dropped: enough to hold its place and estimate its height. */
export interface Stub {
  readonly id: MessageId
  readonly role: Role
  /** Characters a reader would see if it were laid out (text, reasoning, tool lines): an estimate's input. */
  readonly shown: number
  /** Messages whose display is folded into another (a tool result shown under its call). */
  readonly folded: boolean
  readonly revision: number
}

/** A message being written by the live turn: text and reasoning by offset. */
export interface Live {
  readonly id: MessageId
  text: string
  reasoning: string
  revision: number
}

const KEEP_BODIES = 1200

export class TranscriptStore {
  private ids: MessageId[] = []
  private readonly stubs = new Map<MessageId, Stub>()
  private readonly bodies = new Map<MessageId, Message>()
  private readonly live = new Map<MessageId, Live>()
  /** Older messages exist in the store that are not in `ids` yet. */
  more = true
  /** Bumped on every change a view could see. */
  revision = 0

  get count(): number {
    return this.ids.length
  }

  idAt(index: number): MessageId | undefined {
    return this.ids[index]
  }

  indexOf(id: MessageId): number {
    return this.ids.lastIndexOf(id)
  }

  get oldest(): MessageId | undefined {
    return this.ids[0]
  }

  stub(id: MessageId): Stub | undefined {
    return this.stubs.get(id)
  }

  body(id: MessageId): Message | undefined {
    return this.bodies.get(id)
  }

  liveOf(id: MessageId): Live | undefined {
    return this.live.get(id)
  }

  /** Providers may restart call numbering on each reply. Only the consecutive tool rows
   * after this assistant message can answer its calls, even when pages arrived out of order. */
  resultsAfter(index: number) {
    const parts = new Map<ToolCallId, ToolResultPart>()
    const versions: number[] = []
    for (let i = index + 1; i < this.ids.length; i++) {
      const id = this.ids[i]
      if (id === undefined) break
      const stub = this.stubs.get(id)
      if (stub?.role !== 'tool') break
      const message = this.bodies.get(id)
      versions.push(message ? stub.revision : -1)
      for (const part of message?.parts ?? []) {
        if (part.kind === 'tool_result') parts.set(part.call, part)
      }
    }
    return { parts, key: versions.join(',') }
  }

  /** The newest page (`older = false`) or an older one; merged by id, so a page seen twice changes nothing. */
  addPage(messages: readonly Message[], more: boolean, older: boolean): void {
    const fresh = messages.filter(m => !this.stubs.has(m.id))
    for (const m of messages) this.remember(m)
    if (older) {
      this.ids = [...fresh.map(m => m.id), ...this.ids]
      this.more = more
    } else {
      this.ids.push(...fresh.map(m => m.id))
      if (this.ids.length === fresh.length) this.more = more
    }
    this.revision++
  }

  /** A message the live turn stored (`message.committed`): appended once, its live text dropped. */
  commit(message: Message): void {
    this.remember(message)
    if (this.indexOf(message.id) < 0) this.ids.push(message.id)
    this.live.delete(message.id)
    this.revision++
  }

  /** A message the live turn started: it holds its place at the end until it is committed. */
  start(id: MessageId): Live {
    let l = this.live.get(id)
    if (l === undefined) {
      l = { id, text: '', reasoning: '', revision: 0 }
      this.live.set(id, l)
      if (this.indexOf(id) < 0) this.ids.push(id)
      this.stubs.set(id, { id, role: 'assistant', shown: 0, folded: false, revision: this.revision })
      this.revision++
    }
    return l
  }

  /** Write text at `offset` (characters). A delta wholly inside what is held is a replay and changes nothing. */
  write(id: MessageId, field: 'text' | 'reasoning', offset: number, text: string): boolean {
    const l = this.start(id)
    const held = l[field]
    if (offset + text.length <= held.length) return false
    if (offset > held.length) return false // a gap: the stream's reset will bring the whole text
    l[field] = held.slice(0, offset) + text
    l.revision++
    this.revision++
    return true
  }

  /** Messages a rewind took back. */
  remove(ids: readonly MessageId[]): void {
    const gone = new Set(ids)
    this.ids = this.ids.filter(id => !gone.has(id))
    for (const id of ids) {
      this.stubs.delete(id)
      this.bodies.delete(id)
      this.live.delete(id)
    }
    this.revision++
  }

  /** Drop bodies far from `index`, keeping `KEEP_BODIES` around it; ids and stubs stay. */
  trim(index: number): MessageId[] {
    if (this.bodies.size <= KEEP_BODIES) return []
    const lo = Math.max(0, index - KEEP_BODIES / 2)
    const hi = lo + KEEP_BODIES
    const dropped: MessageId[] = []
    for (const id of this.bodies.keys()) {
      const i = this.indexOf(id)
      if (i < lo || i >= hi) dropped.push(id)
    }
    for (const id of dropped) this.bodies.delete(id)
    if (dropped.length > 0) this.revision++
    return dropped
  }

  /** The id of the nearest message before `index` whose body is not held (the page to fetch), if any. */
  missingNear(index: number): MessageId | undefined {
    for (let d = 0; d < 200; d++) {
      for (const i of [index - d, index + d]) {
        const id = this.ids[i]
        if (id !== undefined && !this.bodies.has(id) && !this.live.has(id)) return id
      }
    }
    return undefined
  }

  private remember(m: Message): void {
    this.bodies.set(m.id, m)
    let shown = 0
    let folded = m.role === 'tool' || m.display_kind === 'hidden'
    for (const p of m.parts) {
      switch (p.kind) {
        case 'text':
        case 'reasoning':
          shown += p.text.length
          break
        case 'tool_call':
          shown += 80
          break
        case 'tool_result':
        case 'output_cut':
        case 'program':
          break
        case 'attachment':
          shown += 40
          break
        default: {
          const _exhaustive: never = p
          return _exhaustive
        }
      }
    }
    if (m.role === 'tool' && m.parts.length === 0) folded = true
    this.stubs.set(m.id, { id: m.id, role: m.role, shown, folded, revision: this.revision })
  }
}
