/**
 * The open session as the wire tells it: the transcript (paged store), the live turn, open prompts,
 * the server's queue, notices. `apply(event)` is the only way wire events change it; it does no I/O.
 * Identity is carried by the wire (message ids, call ids, prompt ids): everything merges by id, so a
 * replayed or duplicated event changes nothing (bug classes T1, T2, T12). Background processes and
 * delegations arrive as whole values (`process.changed`, `delegation.changed`): the newest replaces.
 */

import {
  isJsonObject,
  parseJson,
  type Delegation,
  type Event,
  type Message,
  type MessageId,
  type Process,
  type Prompt,
  type PromptId,
  type QueuedInput,
  type Session,
  type SessionId,
  type ToolCallId,
  type ToolEnd,
  type TurnId,
  type TurnPhase,
  type Usage,
  type WithdrawReason,
} from '@hermes/wire'
import type { ToolCall, ToolLive } from '../transcript/layout'
import { TranscriptStore } from '../transcript/store'
import type { TurnEnd } from '../views/states'
import type { CallView } from '../views/values'

export type Turn =
  | {
      readonly kind: 'idle'
      /** How the last turn of this session ended, while this client watched it. */
      readonly finished: (TurnEnd & { readonly at: number }) | null
    }
  | {
      readonly kind: 'running'
      readonly id: TurnId
      readonly phase: TurnPhase
      readonly startedAt: number
      readonly stopping: boolean
    }

interface Tool {
  readonly name: string
  readonly message: MessageId
  readonly arguments: string
  readonly startedAt: number | null
  /** Null while it runs. */
  end: ToolEnd | null
  /** How long it ran, as the server measured it. */
  seconds: number | null
  progress: string
  finishedAt: number | null
}

/** Why a question card went away without your answer, in words (`prompt.closed.reason`). */
const WITHDRAWN: Record<WithdrawReason, string> = {
  turn_ended: 'the question went away: the turn ended',
  cancelled: 'the question went away: the tool stopped waiting',
  timed_out: 'the question timed out unanswered',
  undelivered: 'the question could not be shown in time',
  late: 'your answer came after the question had closed',
}

/** The commands a `terminal` call ran and the goals a `delegate_task` call gave, from its arguments. */
function asked(call: ToolCall): { readonly command: string | null; readonly goals: readonly string[] } {
  const v = parseJson(call.arguments)
  if (!isJsonObject(v)) return { command: null, goals: [] }
  const command = typeof v['command'] === 'string' ? v['command'] : null
  const tasks = v['tasks']
  const goals = Array.isArray(tasks)
    ? tasks.flatMap(x => (isJsonObject(x) && typeof x['goal'] === 'string' ? [x['goal']] : []))
    : typeof v['goal'] === 'string'
      ? [v['goal']]
      : []
  return { command, goals }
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
  notices: NoticeRow[] = []
  usage: Usage | null = null
  /** The session's background processes and delegations, by id, as their last value said. */
  readonly processes = new Map<string, Process>()
  readonly delegations = new Map<string, Delegation>()
  private readonly tools = new Map<ToolCallId, Tool>()
  private readonly closed = new Set<PromptId>()

  constructor(readonly id: SessionId) {}

  /**
   * A tool call as it stands now, with what it started. A call this client did not see run (a stored
   * one) has no live part, but still shows the processes and agents it started.
   * Until the wire links a process or delegation to its call (asked: `plans/product.md`, "From terminal
   * round 3"), a `terminal` call owns the processes whose command it ran, and a `delegate_task` call the
   * delegation whose goals it gave; while the call is live, only those started while it ran.
   */
  tool(call: ToolCall, now: number): ToolLive | undefined {
    const t = this.tools.get(call.call)
    const prompt = this.prompts.some(p => p.kind === 'approval' && p.call === call.call)
    const view: CallView | null =
      t === undefined
        ? null
        : prompt && t.end === null
          ? { kind: 'waiting' }
          : t.end === null
            ? { kind: 'running', seconds: t.startedAt === null ? null : Math.max(0, now - t.startedAt), progress: t.progress }
            : { kind: 'ended', end: t.end, seconds: t.seconds }
    const window = (at: number): boolean =>
      t?.startedAt === undefined || t.startedAt === null || (at >= t.startedAt - 1 && (t.finishedAt === null || at <= t.finishedAt + 1))
    const { command, goals } = call.name === 'terminal' || call.name === 'delegate_task' ? asked(call) : { command: null, goals: [] }
    const processes =
      command === null ? [] : [...this.processes.values()].filter(p => p.command === command && window(p.started_at))
    const delegation =
      goals.length === 0
        ? null
        : ([...this.delegations.values()]
            .filter(d => window(d.started_at) && d.children.length === goals.length && d.children.every(c => goals[c.index] === c.goal))
            .at(-1) ?? null)
    if (view === null && processes.length === 0 && delegation === null) return undefined
    const tick = (since: number): number => Math.floor(now - since)
    const key = [
      view === null ? '-' : view.kind === 'running' ? `r${view.seconds === null ? '' : Math.floor(view.seconds)}${view.progress.length}` : view.kind === 'waiting' ? 'w' : `e${view.end}${view.seconds ?? ''}`,
      ...processes.map(p => `${p.id}${JSON.stringify(p.state)}${p.output.seen}${p.output.read ? 1 : 0}${p.watch.hits}${p.state.kind === 'running' ? tick(p.state.since) : ''}`),
      delegation === null ? '' : delegation.children.map(c => (c.state.kind === 'running' ? `r${c.state.activity ?? ''}${c.state.tools}${tick(c.state.since)}` : c.state.kind)).join(','),
    ].join('|')
    return { view, processes, delegation, key }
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
    for (const [call, t] of this.tools) if (t.end === null) out.push({ call, name: t.name })
    return out
  }

  /** Processes still running, and delegated agents still working (the status line's counts). */
  background(): { readonly processes: number; readonly agents: number } {
    let processes = 0
    let agents = 0
    for (const p of this.processes.values()) if (p.state.kind === 'running') processes++
    for (const d of this.delegations.values())
      for (const c of d.children) if (c.state.kind === 'running' || c.state.kind === 'queued') agents++
    return { processes, agents }
  }

  apply(event: Event, now: number): void {
    switch (event.kind) {
      case 'reset': {
        const s = event.state
        this.prompts = s === null ? [] : s.prompts.filter(p => !this.closed.has(p.id))
        this.queue = s?.queue ?? []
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
              end: t.end,
              seconds: null,
              progress: t.progress,
              finishedAt: null,
            })
        }
        return
      }
      case 'turn.started':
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
      case 'tool.started':
        if (!this.tools.has(event.call))
          this.tools.set(event.call, {
            name: event.name,
            message: event.message,
            arguments: event.arguments,
            startedAt: event.started_at ?? now,
            end: null,
            seconds: null,
            progress: '',
            finishedAt: null,
          })
        this.store.revision++
        return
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
          t.end = event.end
          t.seconds = event.duration_s
          t.finishedAt = t.startedAt === null || event.duration_s === null ? now : t.startedAt + event.duration_s
          this.store.revision++
        }
        return
      }
      case 'message.committed':
        this.store.commit(event.message)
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
      case 'prompt.closed':
        this.closed.add(event.prompt)
        if (event.reason !== null && this.prompts.some(p => p.id === event.prompt))
          this.notices = [...this.notices, { level: 'warning', text: WITHDRAWN[event.reason] }]
        this.prompts = this.prompts.filter(p => p.id !== event.prompt)
        this.store.revision++
        return
      case 'turn.finished': {
        const startedAt = this.turn.kind === 'running' ? this.turn.startedAt : now
        let tools = 0
        for (const t of this.tools.values()) if (t.startedAt !== null && t.startedAt >= startedAt - 1) tools++
        this.turn = {
          kind: 'idle',
          finished: { at: now, outcome: event.outcome, error: event.error, seconds: Math.max(0, now - startedAt), tools },
        }
        this.usage = event.usage
        for (const [call, t] of this.tools)
          if (t.end === null) this.tools.set(call, { ...t, end: 'interrupted', finishedAt: now })
        this.prompts = this.prompts.filter(p => p.turn !== event.turn)
        this.store.revision++
        return
      }
      case 'queue.changed':
        this.queue = event.queue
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
      case 'plugin.event':
      case 'delegation.changed':
        this.delegations.set(event.delegation.id, event.delegation)
        this.store.revision++
        return
      case 'process.changed':
        this.processes.set(event.process.id, event.process)
        this.store.revision++
        return
      default: {
        const _exhaustive: never = event
        return _exhaustive
      }
    }
  }

  /** The lists the server holds (`processes.list`, `delegations.list`): on open and after a reconnect. */
  known(processes: readonly Process[], delegations: readonly Delegation[]): void {
    for (const p of processes) this.processes.set(p.id, p)
    for (const d of delegations) this.delegations.set(d.id, d)
    this.store.revision++
  }

  /** A page of stored messages arrived (`sessions.messages`). */
  page(messages: readonly Message[], more: boolean, older: boolean): void {
    this.store.addPage(messages, more, older)
  }

  /** The newest message id held (for `before` when paging older). */
  oldest(): MessageId | undefined {
    return this.store.oldest
  }
}
