/**
 * The open session as the wire tells it: the transcript (paged store), the live turn, open prompts,
 * the server's queue, notices. `apply(event)` is the only way wire events change it; it does no I/O.
 * Identity is carried by the wire (message ids, call ids, prompt ids): everything merges by id, so a
 * replayed or duplicated event changes nothing (bug classes T1, T2, T12).
 */

import { parseId, SessionActivity, type Activity, type RefusedBy } from '@hermes/wire'
import type {
  Event,
  Process,
  ToolEnd,
  Message,
  MessageId,
  Prompt,
  PromptId,
  QueuedInput,
  Session,
  SessionId,
  ToolCallId,
  TurnId,
  TurnOutcome,
  TurnPhase,
  Usage,
} from '@hermes/wire'
import type { Delegated, ToolCall, ToolLive, ToolState } from '../transcript/layout'
import { Forest } from '../views/delegation'
import { byPerson } from '../views/turn'
import { TranscriptStore } from '../transcript/store'
import { Speed } from '../model/speed'

export type Turn =
  | {
      readonly kind: 'idle'
      readonly finished: Finished | null
    }
  | {
      readonly kind: 'running'
      readonly id: TurnId
      readonly phase: TurnPhase
      readonly startedAt: number
      readonly stopping: boolean
    }

/** How the last turn ended, for the line that says so (SPEC §7.2): `lost` is a turn the backend took with it. */
export interface Finished {
  readonly at: number
  readonly outcome: TurnOutcome | 'lost'
  readonly error: string | null
  /** Seconds the turn ran, by this client's clock (0 when it was not seen starting). */
  readonly took: number
  /** Tool calls the turn made. */
  readonly tools: number
  /** Tokens the model wrote (`usage.output_tokens`; 0 when unknown). */
  readonly output: number
}

interface Tool {
  readonly name: string
  readonly message: MessageId
  readonly arguments: string
  readonly startedAt: number
  state: ToolState
  progress: string
  finishedAt: number | null
  /** How it ended (`tool.finished.end`), once it has. */
  end: ToolEnd | null
  /** How long it ran by the server's clock, once it ended. */
  duration: number | null
  /** Why a refused call did not run (`tool.finished.refused_by`, core R7). */
  refusedBy: RefusedBy | null
}

export interface NoticeRow {
  readonly level: 'info' | 'warning' | 'error'
  readonly text: string
}

export class SessionState {
  readonly store = new TranscriptStore()
  turn: Turn = { kind: 'idle', finished: null }
  info: Session | null = null
  prompts: Prompt[] = []
  queue: readonly QueuedInput[] = []
  /** A person's Stop holds the queue: nothing in it starts until new input or `turn.resume` (harness 33). */
  held = false
  notices: NoticeRow[] = []
  usage: Usage | null = null
  private readonly tools = new Map<ToolCallId, Tool>()
  private readonly closed = new Set<PromptId>()
  /** Calls whose approval closed with nobody answering (`prompt.closed` `expired`). */
  private readonly expired = new Set<ToolCallId>()
  /** Turns this client saw end, under their last message (`endOf`). */
  private readonly ends = new Map<MessageId, Finished>()

  activity: Activity = { processes: [], delegations: [] }
  readonly work: SessionActivity
  /** The model's recent speed in this conversation (the status line's latency and tokens per second). */
  readonly speed = new Speed()
  private forest = new Forest([])
  private readonly local = new Set<MessageId>()

  /** What background work runs now: a delegated agent running or waiting to, a process running. */
  live(): { readonly agents: boolean; readonly processes: boolean } {
    const { processes, delegations } = this.activity
    return {
      agents: delegations.some(d =>
        d.children.some(c => c.state.kind === 'running' || c.state.kind === 'queued'),
      ),
      processes: processes.some(p => p.state.kind === 'running'),
    }
  }

  /** When this UI last saw each process's output grow (Unix seconds): the panel says how fresh a tail is. */
  readonly outputAt = new Map<string, number>()

  constructor(readonly id: SessionId) {
    this.work = new SessionActivity(id, value => {
      const before = new Map(this.activity.processes.map(p => [p.id, p.output.seen]))
      for (const p of value.processes)
        if (before.get(p.id) !== p.output.seen && p.output.tail !== '')
          this.outputAt.set(p.id, Date.now() / 1000)
      this.activity = value
    })
  }

  tool(call: ToolCallId, now: number): ToolLive | undefined {
    const t = this.tools.get(call)
    if (t === undefined) return undefined
    const end = t.finishedAt ?? now
    return {
      state: t.state,
      progress: t.progress,
      seconds: t.duration ?? Math.max(0, end - t.startedAt),
      end: t.end,
      asking: this.prompts.some(p => p.call === call),
      expired: this.expired.has(call),
      refusedBy: t.refusedBy,
      now,
    }
  }

  /** The background process a tool call started (`Process.started_by.call`, core R1), to draw under the call. */
  processOf(call: ToolCallId): Process | undefined {
    return this.activity.processes.find(p => p.started_by.call === call)
  }

  /** The delegation a `delegate_task` call made, with the trees its children made, to draw under the call. */
  delegated(call: ToolCallId, now: number): Delegated | undefined {
    if (this.forest.delegations !== this.activity.delegations)
      this.forest = new Forest(this.activity.delegations)
    const forest = this.forest
    const tree = forest.made(call)
    return tree === undefined
      ? undefined
      : { tree, sub: session => forest.sub(session), now, model: this.info?.model ?? null }
  }

  /** Tool calls the live turn started for a message, in the order they started. */
  callsOf(message: MessageId): ToolCall[] {
    const out: ToolCall[] = []
    for (const [call, t] of this.tools)
      if (t.message === message) out.push({ call, name: t.name, arguments: t.arguments })
    return out
  }

  /** The running tool calls, oldest first (the activity line names the newest). */
  running(): { readonly call: ToolCallId; readonly name: string }[] {
    const out: { call: ToolCallId; name: string }[] = []
    for (const [call, t] of this.tools) if (t.state === 'running') out.push({ call, name: t.name })
    return out
  }

  /**
   * The running turn's end: how long it ran and how many calls it made (`tools` holds this turn's only). Kept
   * under the turn's last message, so the transcript draws it as that turn's last row.
   */
  private ended(now: number, outcome: Finished['outcome'], error: string | null, output: number): Finished {
    const took = this.turn.kind === 'running' ? Math.max(0, now - this.turn.startedAt) : 0
    const tools = [...this.tools.values()].filter(t => t.state !== 'queued').length
    const finished = { at: now, outcome, error, took, tools, output }
    const last = this.store.idAt(this.store.count - 1)
    if (last !== undefined && !saidElsewhere(outcome, error)) this.ends.set(last, finished)
    return finished
  }

  /** How the turn that *message* closed ended, when this client saw it run. */
  endOf(message: MessageId): Finished | undefined {
    return this.ends.get(message)
  }

  /**
   * The backend stopped while a turn ran (designer #28, SPEC §12): the turn ends as interrupted with that
   * reason, its running calls stopped, its prompts gone. Whether anything was lost is said once; the
   * user's message stays in the transcript and in the history (Up then Enter sends it again).
   */
  lost(now: number): boolean {
    if (this.turn.kind !== 'running') return false
    this.turn = { kind: 'idle', finished: this.ended(now, 'lost', null, 0) }
    for (const [call, t] of this.tools)
      if (t.state === 'running' || t.state === 'queued')
        this.tools.set(call, {
          ...t,
          state: 'error',
          finishedAt: now,
          end: t.state === 'running' ? 'interrupted' : 'not_run',
        })
    this.prompts = []
    this.store.revision++
    return true
  }

  apply(event: Event, now: number): void {
    switch (event.kind) {
      case 'reset': {
        this.tools.clear()
        const s = event.state
        this.prompts = s === null ? [] : s.prompts.filter(p => !this.closed.has(p.id))
        this.queue = s?.queue ?? []
        this.held = s?.held ?? false
        const turn = s?.turn ?? null
        if (turn === null) {
          if (this.turn.kind === 'running') this.turn = { kind: 'idle', finished: null }
        } else {
          this.turn = {
            kind: 'running',
            id: turn.id,
            phase: turn.phase,
            startedAt: turn.started_at,
            stopping: turn.stopping,
          }
          for (const m of turn.messages) {
            this.store.write(m.id, 'text', 0, m.text)
            this.store.write(m.id, 'reasoning', 0, m.reasoning)
          }
          for (const t of turn.tools)
            this.tools.set(t.call, {
              name: t.name,
              message: t.message,
              arguments: t.arguments,
              startedAt: t.started_at,
              state: t.status,
              progress: t.progress,
              finishedAt: null,
              end: t.end,
              duration: null,
              // A refused call's reason arrives with its stored row (`ending.refused_by`), not in the snapshot.
              refusedBy: null,
            })
        }
        return
      }
      case 'turn.started':
        this.tools.clear()
        this.turn = { kind: 'running', id: event.turn, phase: 'requesting', startedAt: now, stopping: false }
        this.store.commit(event.message)
        return
      case 'message.started':
        this.store.start(event.message)
        return
      case 'text.delta':
        this.store.write(event.message, 'text', event.offset, event.text)
        return
      case 'reasoning.delta':
        this.store.write(event.message, 'reasoning', event.offset, event.text)
        return
      case 'tool.started': {
        const known = this.tools.get(event.call)
        if (known === undefined || known.state === 'queued' || known.message !== event.message)
          this.tools.set(event.call, {
            name: event.name,
            message: event.message,
            arguments: event.arguments,
            startedAt: event.started_at,
            state: 'running',
            progress: '',
            finishedAt: null,
            end: null,
            refusedBy: null,
            duration: null,
          })
        this.store.revision++
        return
      }
      case 'tool.progress': {
        const t = this.tools.get(event.call)
        if (t !== undefined) {
          t.progress = event.text
          this.store.revision++
        }
        return
      }
      case 'tool.finished': {
        const t = this.tools.get(event.call)
        if (t !== undefined) {
          t.state = event.is_error ? 'error' : 'done'
          t.finishedAt = now
          t.end = event.end
          t.duration = event.duration_s
          t.refusedBy = event.refused_by
          this.store.revision++
        }
        return
      }
      case 'message.committed':
        this.store.commit(event.message)
        // The running turn's calls are drawn queued until each starts (never `■ no result` while it waits).
        if (this.turn.kind === 'running' && event.turn === this.turn.id)
          for (const part of event.message.parts)
            if (part.kind === 'tool_call' && !this.tools.has(part.call))
              this.tools.set(part.call, {
                name: part.name,
                message: event.message.id,
                arguments: part.arguments,
                startedAt: now,
                state: 'queued',
                progress: '',
                finishedAt: null,
                end: null,
                refusedBy: null,
                duration: null,
              })
        return
      case 'turn.phase':
        if (this.turn.kind === 'running') this.turn = { ...this.turn, phase: event.phase }
        return
      case 'turn.stopping':
        if (this.turn.kind === 'running') this.turn = { ...this.turn, stopping: true }
        return
      case 'prompt.opened':
        if (!this.closed.has(event.prompt.id) && !this.prompts.some(p => p.id === event.prompt.id))
          this.prompts = [...this.prompts, event.prompt]
        return
      case 'prompt.progress':
        this.prompts = this.prompts.map(p =>
          p.id === event.prompt && p.kind === 'clarify'
            ? { ...p, locked: { ...p.locked, [event.question]: event.answer } }
            : p,
        )
        this.store.revision++
        return
      case 'prompt.closed': {
        this.closed.add(event.prompt)
        const call = this.prompts.find(p => p.id === event.prompt)?.call ?? null
        if (call !== null && event.outcome === 'expired') this.expired.add(call)
        this.prompts = this.prompts.filter(p => p.id !== event.prompt)
        this.store.revision++
        return
      }
      case 'turn.finished':
        this.turn = {
          kind: 'idle',
          finished: this.ended(now, event.outcome, event.error, event.usage.output_tokens),
        }
        this.usage = event.usage
        this.speed.add(event.usage)
        // A call still running when the turn ended was cut off by the stop; a queued one never got to run.
        for (const [call, t] of this.tools)
          if (t.state === 'running' || t.state === 'queued')
            this.tools.set(call, {
              ...t,
              state: 'error',
              finishedAt: now,
              end: t.state === 'running' && event.outcome === 'interrupted' ? 'interrupted' : 'not_run',
            })
        this.prompts = this.prompts.filter(p => p.turn !== event.turn)
        // A person's stop is said by the end row alone (`■ stopped by you`); any other words (a failure, a
        // cut's or a loop's explanation, a shutdown) stay a notice under it.
        if (event.error !== null && !byPerson(event.outcome, event.error))
          this.notices = [...this.notices, { level: 'error', text: event.error }]
        this.store.revision++
        return
      case 'queue.changed':
        this.queue = event.queue
        this.held = event.held
        return
      case 'session.updated':
        this.info = event.session
        return
      case 'notice':
        this.notices = [...this.notices.slice(-20), { level: event.level, text: event.text }]
        return
      case 'history.rewound':
        this.store.remove(event.removed)
        return
      case 'sessions.changed':
      case 'config.changed':
      case 'bot_relay.outbox.pending':
      case 'plugin.event':
        return
      case 'delegation.changed':
      case 'process.changed':
      case 'process.output':
        this.work.receive(event)
        return
      case 'program.changed': // drawn under its execute_code row once the terminal UI has the view
        return
      default: {
        const _exhaustive: never = event
        return _exhaustive
      }
    }
  }

  /** A page of stored messages arrived (`sessions.messages`). */
  page(messages: readonly Message[], more: boolean, older: boolean): void {
    this.store.addPage(messages, more, older)
  }

  /** The oldest stored message held (for `before` when paging older): rows only this screen has are skipped. */
  oldest(): MessageId | undefined {
    for (let i = 0; i < this.store.count; i++) {
      const id = this.store.idAt(i)
      if (id !== undefined && !this.local.has(id)) return id
    }
    return undefined
  }

  /**
   * A row only this screen shows (a `!command` and what it printed): never stored, gone when the chat is
   * opened again, as in `main`'s TUI.
   */
  addLocal(role: 'user' | 'system', text: string, now: number): void {
    const id = parseId('MessageId', `local-${this.local.size + 1}-${Math.round(now * 1000)}`)
    if (id === null) return
    this.local.add(id)
    this.store.commit({
      id,
      role,
      parts: [{ kind: 'text', text }],
      created_at: now,
      display_kind: null,
      widget: null,
    })
  }
}

/**
 * A failure is said by its error block, a turn lost with the backend by its notice, so neither gets an end row.
 * A stop, a cut or a budget end carries words in `error` too (`interrupted`), but its end row says how it ended.
 */
function saidElsewhere(outcome: Finished['outcome'], error: string | null): boolean {
  return outcome === 'failed' || outcome === 'lost' || (outcome === 'answered' && error !== null)
}
