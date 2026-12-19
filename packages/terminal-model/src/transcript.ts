/**
 * The conversation on screen: one store keyed by the ids the wire carries.
 *
 * - A user row's id is its request id: the row drawn at Enter, `turn.started` and the stored row
 *   are one row. An assistant row's id is fixed at `message.started` and is its stored id. A tool
 *   call keeps the model's call id. Nothing is ever matched by text (bug class T1).
 * - Text deltas are written at their code-point offset, so a repeated or replayed delta changes
 *   nothing and a gap stays a gap until filled (T2). A stored message replaces what deltas drew.
 * - Every event is idempotent: applying any event again, at any later point, leaves the store
 *   as it was. Views read `rows()`; `version` changes whenever they must redraw.
 */

import type { Event, LiveState, Message, MessageId, ToolCallId, TurnId, TurnOutcome } from '@hermes/wire'

export type ToolStatus = 'running' | 'done' | 'error'

export interface ToolCall {
  readonly call: ToolCallId
  readonly name: string
  readonly args: string
  readonly status: ToolStatus
  readonly progress: string
  readonly result: string | null
  readonly startedAt: number
  readonly finishedAt: number | null
}

export interface UserRow {
  readonly kind: 'user'
  readonly id: string
  readonly text: string
  /** Drawn at Enter; the backend has not admitted it yet. */
  readonly pending: boolean
  /** How the composer showed it (paste chips as labels), when this process sent it. */
  readonly display: string | null
  /** The texts of the pastes it carried, in order (each gets a foldable section). */
  readonly pastes: readonly string[]
}

export interface AssistantRow {
  readonly kind: 'assistant'
  readonly id: string
  readonly turn: TurnId | null
  readonly text: string
  readonly reasoning: string
  readonly tools: readonly ToolCall[]
  readonly stored: boolean
  /** The turn this row belongs to was interrupted and this is its last reply. */
  readonly interrupted: boolean
}

/** A line the client adds: a slash command echo, its output, an error, a notice. */
export interface NoteRow {
  readonly kind: 'note'
  readonly id: string
  readonly tone: 'slash' | 'system' | 'error' | 'warn' | 'failure' | 'panel' | 'clarify'
  readonly text: string
  /** A boxed panel (`/help`): sections of `[key, value]` rows under a title (`text`). */
  readonly sections?: readonly {
    readonly title: string
    readonly rows: readonly (readonly [string, string])[]
  }[]
}

export type Row = UserRow | AssistantRow | NoteRow

export interface TurnInfo {
  readonly id: TurnId
  readonly request: string
  readonly outcome: TurnOutcome | null
  readonly error: string | null
  readonly startedAt: number
  readonly finishedAt: number | null
}

interface Assistant {
  turn: TurnId | null
  chars: string[]
  /** Deltas past the end, by offset, applied once the gap before them fills. */
  held: Map<number, string>
  reasoning: string[]
  heldReasoning: Map<number, string>
  /** Keys into `calls` (a provider may reuse a call id in a later reply). */
  tools: string[]
  stored: boolean
}

function write(chars: string[], held: Map<number, string>, offset: number, text: string): boolean {
  if (offset > chars.length) {
    held.set(offset, text)
    return false
  }
  let changed = false
  let at = offset
  for (const cp of text) {
    if (chars[at] !== cp) {
      chars[at] = cp
      changed = true
    }
    at += 1
  }
  // A held delta may now continue the text.
  for (;;) {
    const next = held.get(chars.length)
    if (next === undefined) break
    held.delete(chars.length)
    for (const cp of next) chars.push(cp)
    changed = true
  }
  return changed
}

export class Transcript {
  private readonly order: string[] = []
  private readonly users = new Map<
    string,
    { text: string; pending: boolean; display: string | null; pastes: readonly string[] }
  >()
  private readonly assistants = new Map<string, Assistant>()
  private readonly notes = new Map<string, NoteRow>()
  private readonly calls = new Map<string, ToolCall>()
  /** The newest call with each id: where progress, finish and result for that id go. */
  private readonly latest = new Map<ToolCallId, string>()
  /** A tool result row's id to the call it answers (from `tool.finished`), so replays land right. */
  private readonly results = new Map<string, string>()
  private readonly turnInfo = new Map<TurnId, TurnInfo>()
  /** Messages a running turn took in (busy mode `interrupt`): drawn as a note, never as a prompt. */
  private readonly corrections = new Set<string>()
  private noteSeq = 0
  version = 0

  constructor(private readonly now: () => number = Date.now) {}

  private place(id: string): void {
    if (!this.users.has(id) && !this.assistants.has(id) && !this.notes.has(id)) this.order.push(id)
  }

  /** The row drawn when the user presses Enter, under the request id the send will carry. */
  submit(request: string, text: string, display: string | null = null, pastes: readonly string[] = []): void {
    if (this.users.has(request)) return
    this.place(request)
    this.users.set(request, { text, pending: true, display, pastes })
    this.version += 1
  }

  /** A row the backend never sent back: the send failed before admission. */
  retract(request: string): void {
    const user = this.users.get(request)
    if (user === undefined || !user.pending) return
    this.users.delete(request)
    this.order.splice(this.order.indexOf(request), 1)
    this.version += 1
  }

  /**
   * A message sent while `turn` ran that the turn took in as a correction (the receipt said
   * `redirected`): main draws `correction redirected` under the turn's prompt, and no prompt row
   * for the message itself.
   */
  redirected(request: string, turn: TurnId | null): void {
    if (this.corrections.has(request)) return
    this.corrections.add(request)
    if (this.users.delete(request)) this.order.splice(this.order.indexOf(request), 1)
    const prompt = turn === null ? undefined : this.turnInfo.get(turn)?.request
    const at = prompt === undefined ? -1 : this.order.indexOf(prompt)
    this.note('system', 'correction redirected', undefined, at < 0 ? undefined : this.order[at + 1])
  }

  /** A client line; `before` puts it ahead of that row (else at the end). */
  note(tone: NoteRow['tone'], text: string, sections?: NoteRow['sections'], before?: string): string {
    this.noteSeq += 1
    const id = `note:${this.noteSeq}`
    const at = before === undefined ? -1 : this.order.indexOf(before)
    if (at >= 0) this.order.splice(at, 0, id)
    else this.order.push(id)
    this.notes.set(
      id,
      sections === undefined ? { kind: 'note', id, tone, text } : { kind: 'note', id, tone, text, sections },
    )
    this.version += 1
    return id
  }

  /** Forget everything (a new session). */
  clear(): void {
    this.order.length = 0
    this.users.clear()
    this.assistants.clear()
    this.notes.clear()
    this.calls.clear()
    this.latest.clear()
    this.results.clear()
    this.turnInfo.clear()
    this.corrections.clear()
    this.version += 1
  }

  apply(event: Event): void {
    if (this.applyInner(event)) this.version += 1
  }

  private assistant(id: string, turn: TurnId | null): Assistant {
    let row = this.assistants.get(id)
    if (row === undefined) {
      this.place(id)
      row = {
        turn,
        chars: [],
        held: new Map(),
        reasoning: [],
        heldReasoning: new Map(),
        tools: [],
        stored: false,
      }
      this.assistants.set(id, row)
    } else if (row.turn === null && turn !== null) row.turn = turn
    return row
  }

  private applyInner(event: Event): boolean {
    switch (event.kind) {
      case 'turn.started': {
        if (!this.turnInfo.has(event.turn)) {
          this.turnInfo.set(event.turn, {
            id: event.turn,
            request: event.request,
            outcome: null,
            error: null,
            startedAt: this.now(),
            finishedAt: null,
          })
        }
        this.storeMessage(event.message, event.turn)
        return true
      }
      case 'message.started':
        this.assistant(event.message, event.turn)
        return true
      case 'text.delta': {
        const row = this.assistants.get(event.message) ?? this.assistant(event.message, null)
        return !row.stored && write(row.chars, row.held, event.offset, event.text)
      }
      case 'reasoning.delta': {
        const row = this.assistants.get(event.message) ?? this.assistant(event.message, null)
        return !row.stored && write(row.reasoning, row.heldReasoning, event.offset, event.text)
      }
      case 'tool.started': {
        const row = this.assistant(event.message, event.turn)
        const key = this.callKey(event.message, event.call)
        if (!row.tools.includes(key)) row.tools.push(key)
        const known = this.calls.get(key)
        if (known !== undefined) {
          // A committed assistant row may introduce the call before its start event.
          if (known.status === 'running')
            this.calls.set(key, { ...known, startedAt: event.started_at * 1000 })
          return true
        }
        this.calls.set(key, {
          call: event.call,
          name: event.name,
          args: event.arguments,
          status: 'running',
          progress: '',
          result: null,
          startedAt: event.started_at * 1000,
          finishedAt: null,
        })
        return true
      }
      case 'tool.progress': {
        const key = this.latest.get(event.call) ?? ''
        const call = this.calls.get(key)
        if (call === undefined || call.status !== 'running') return false
        this.calls.set(key, { ...call, progress: event.text })
        return true
      }
      case 'tool.finished': {
        if (this.results.has(event.result)) return false // seen before: a replay
        const key = this.latest.get(event.call) ?? ''
        const call = this.calls.get(key)
        if (call === undefined) return false
        this.results.set(event.result, key)
        if (call.finishedAt !== null) return false
        this.calls.set(key, { ...call, status: event.is_error ? 'error' : 'done', finishedAt: this.now() })
        return true
      }
      case 'message.committed':
        // A failed turn's stored notice: its end line already says it live; pages show it on reopening.
        if (event.message.display_kind === 'failed_turn') return false
        this.storeMessage(event.message, event.turn)
        return true
      case 'turn.finished': {
        const info = this.turnInfo.get(event.turn)
        if (info !== undefined && info.outcome !== null) return false
        this.turnInfo.set(event.turn, {
          id: event.turn,
          request: info?.request ?? '',
          outcome: event.outcome,
          error: event.error,
          startedAt: info?.startedAt ?? this.now(),
          finishedAt: this.now(),
        })
        // A turn that ends leaves no tool running.
        for (const [key, call] of this.calls) {
          if (call.finishedAt === null && this.turnOfCall(key) === event.turn) {
            this.calls.set(key, {
              ...call,
              status: event.outcome === 'answered' ? 'done' : call.status,
              finishedAt: this.now(),
            })
          }
        }
        return true
      }
      case 'reset':
        if (event.state !== null) this.adopt(event.state)
        return true
      case 'config.changed':
      case 'bot_relay.outbox.pending':
      case 'history.rewound':
      case 'notice':
      case 'plugin.event':
      case 'prompt.closed':
      case 'prompt.opened':
      case 'prompt.progress':
      case 'queue.changed':
      case 'session.updated':
      case 'sessions.changed':
      case 'delegation.changed':
      case 'process.changed':
      case 'process.output':
      case 'program.changed':
      case 'turn.phase':
      case 'turn.stopping':
        return false
      default: {
        const _exhaustive: never = event
        return _exhaustive
      }
    }
  }

  private turnOfCall(key: string): TurnId | null {
    for (const row of this.assistants.values()) if (row.tools.includes(key)) return row.turn
    return null
  }

  /**
   * The key of call `call` made by message `message`. A key seen for the first time becomes the
   * newest call with that id; seeing an old one again (a replay) changes nothing.
   */
  private callKey(message: string, call: ToolCallId): string {
    const key = `${message}/${call}`
    if (!this.calls.has(key)) this.latest.set(call, key)
    return key
  }

  /** A stored message: it replaces whatever was drawn for its id. */
  private storeMessage(message: Message, turn: TurnId | null): void {
    if (message.role === 'user') {
      if (this.corrections.has(message.id)) return
      const text = message.parts.map(p => (p.kind === 'text' ? p.text : '')).join('')
      this.place(message.id)
      const local = this.users.get(message.id)
      // The way this process drew it stays while it is the same text.
      const keep = local !== undefined && local.text === text
      this.users.set(message.id, {
        text,
        pending: false,
        display: keep ? local.display : null,
        pastes: keep ? local.pastes : [],
      })
      return
    }
    if (message.role === 'tool') {
      for (const part of message.parts) {
        if (part.kind !== 'tool_result') continue
        const key = this.results.get(message.id) ?? this.latest.get(part.call)
        const call = key === undefined ? undefined : this.calls.get(key)
        if (key === undefined || call === undefined) continue // a result whose call is not on screen
        this.results.set(message.id, key)
        this.calls.set(key, {
          ...call,
          result: part.content,
          status: part.is_error ? 'error' : 'done',
          finishedAt: call.finishedAt ?? this.now(),
        })
      }
      return
    }
    if (message.role !== 'assistant') return
    const row = this.assistant(message.id, turn)
    row.stored = true
    row.chars = [...message.parts.map(p => (p.kind === 'text' ? p.text : '')).join('')]
    // A stored row without reasoning parts keeps what streamed: the backend may not store reasoning.
    const reasoning = message.parts.filter(p => p.kind === 'reasoning')
    if (reasoning.length > 0)
      row.reasoning = [...reasoning.map(p => (p.kind === 'reasoning' ? p.text : '')).join('')]
    row.held.clear()
    row.heldReasoning.clear()
    for (const part of message.parts) {
      if (part.kind !== 'tool_call') continue
      const key = this.callKey(message.id, part.call)
      if (!row.tools.includes(key)) row.tools.push(key)
      if (!this.calls.has(key)) {
        this.calls.set(key, {
          call: part.call,
          name: part.name,
          args: part.arguments,
          status: turn === null ? 'done' : 'running',
          progress: '',
          result: null,
          startedAt: this.now(),
          finishedAt: turn === null ? this.now() : null,
        })
      }
    }
  }

  /** A `reset`: the live turn as the server holds it now. Stored rows stay; stale live ones go. */
  private adopt(state: LiveState): void {
    const live = new Set<string>(state.turn?.messages.map(m => m.id) ?? [])
    for (const [id, row] of this.assistants) {
      if (!row.stored && !live.has(id)) {
        this.assistants.delete(id)
        this.order.splice(this.order.indexOf(id), 1)
      }
    }
    const turn = state.turn
    if (turn === null) return
    if (!this.turnInfo.has(turn.id)) {
      this.turnInfo.set(turn.id, {
        id: turn.id,
        request: turn.request,
        outcome: null,
        error: null,
        startedAt: turn.started_at * 1000,
        finishedAt: null,
      })
    }
    for (const message of turn.messages) {
      const row = this.assistant(message.id, turn.id)
      if (row.stored) continue
      row.chars = [...message.text]
      row.reasoning = [...message.reasoning]
      row.held.clear()
      row.heldReasoning.clear()
    }
    for (const tool of turn.tools) {
      const row = this.assistant(tool.message, turn.id)
      const key = this.callKey(tool.message, tool.call)
      if (!row.tools.includes(key)) row.tools.push(key)
      const known = this.calls.get(key)
      // History alone cannot tell whether a call with no result is still running.
      if (known !== undefined && known.result !== null) continue
      this.calls.set(key, {
        call: tool.call,
        name: tool.name,
        args: tool.arguments,
        status: tool.status,
        progress: tool.progress,
        result: known?.result ?? null,
        startedAt: tool.started_at * 1000,
        finishedAt: tool.status === 'running' ? null : this.now(),
      })
    }
  }

  /** Stored history (a page from `sessions.messages`, oldest first), merged by id ahead of live rows. */
  history(messages: readonly Message[]): void {
    const known = new Set(this.order)
    const ahead: string[] = []
    for (const message of messages) {
      if (message.role === 'tool' || message.role === 'system') {
        this.storeMessage(message, null)
        continue
      }
      if (!known.has(message.id) && !ahead.includes(message.id)) ahead.push(message.id)
      this.storeMessage(message, null)
    }
    // storeMessage appended unknown ids at the end; put the page's rows first, in page order.
    const rest = this.order.filter(id => !ahead.includes(id))
    this.order.length = 0
    this.order.push(...ahead, ...rest)
    this.version += 1
  }

  /** The row that made tool call `call` (the newest call with that id). */
  rowOfCall(call: ToolCallId): string | null {
    const key = this.latest.get(call)
    if (key === undefined) return null
    for (const [id, row] of this.assistants) if (row.tools.includes(key)) return id
    return null
  }

  turn(id: TurnId): TurnInfo | undefined {
    return this.turnInfo.get(id)
  }

  turns(): TurnInfo[] {
    return [...this.turnInfo.values()]
  }

  rows(): Row[] {
    const out: Row[] = []
    const lastOfTurn = new Map<TurnId, string>()
    for (const id of this.order) {
      const a = this.assistants.get(id)
      if (a !== undefined && a.turn !== null) lastOfTurn.set(a.turn, id)
    }
    for (const id of this.order) {
      const user = this.users.get(id)
      if (user !== undefined) {
        out.push({
          kind: 'user',
          id,
          text: user.text,
          pending: user.pending,
          display: user.display,
          pastes: user.pastes,
        })
        continue
      }
      const note = this.notes.get(id)
      if (note !== undefined) {
        out.push(note)
        continue
      }
      const a = this.assistants.get(id)
      if (a === undefined) continue
      const info = a.turn === null ? undefined : this.turnInfo.get(a.turn)
      out.push({
        kind: 'assistant',
        id,
        turn: a.turn,
        text: a.chars.join(''),
        reasoning: a.reasoning.join(''),
        tools: a.tools.flatMap(key => {
          const found = this.calls.get(key)
          return found === undefined ? [] : [found]
        }),
        stored: a.stored,
        interrupted: info?.outcome === 'interrupted' && a.turn !== null && lastOfTurn.get(a.turn) === id,
      })
    }
    return out
  }
}

export type { MessageId }
