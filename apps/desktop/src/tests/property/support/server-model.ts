/**
 * A model of one session on the server, written from `src/hermes/rpc/live/sessions.py` and `_streams.py`:
 * the frames it emits for a generated conversation, its live state after each frame (what a
 * `reset` would carry), its stored log (what `sessions.messages` would answer), and the thread a
 * client that saw every frame should draw. Nothing here calls the transcript store.
 */

import type {
  Attachment,
  AttachmentId,
  Epoch,
  Event,
  EventFrame,
  LiveState,
  LiveTurn,
  Message,
  MessageId,
  MessagePage,
  Part,
  Prompt,
  PromptId,
  QueuedInput,
  RequestId,
  Session,
  SessionId,
  NoticeId,
  ToolCallId,
  TurnId,
  TurnOutcome,
} from '@hermes/wire'
import fc from 'fast-check'

import type { Row, ToolView } from '../../../transcript/types'

export interface ToolSpec {
  readonly name: string
  readonly result: string
  readonly isError: boolean
  readonly ask: 'none' | Prompt['kind']
  readonly progress: number
}

export interface ReplySpec {
  readonly reasoning: string
  readonly text: string
  /** Where deltas are cut, in code points (taken modulo each body's length). */
  readonly cuts: readonly number[]
}

export interface RoundSpec extends ReplySpec {
  readonly tools: readonly ToolSpec[]
}

export interface TurnSpec {
  readonly prompt: string
  readonly attach: boolean
  /** Sent from this window (drawn at Enter); otherwise another client sent it. */
  readonly mine: boolean
  /** Sent while the turn before ran: queued, then started when it finished. */
  readonly queued: boolean
  /** A steer sent during the first tool round; it lands in this turn's transcript. */
  readonly steer: boolean
  /** The server warns before the first model call (a retry notice). */
  readonly notice: boolean
  readonly rounds: readonly RoundSpec[]
  readonly final: ReplySpec
  readonly end: 'answered' | 'failed' | 'interrupted'
  /** Which checkpoint (mid-stream or an open prompt) the failure or interrupt hits. */
  readonly breakAt: number
}

export interface Send {
  readonly request: RequestId
  readonly text: string
  readonly attachments: readonly Attachment[]
  readonly mine: boolean
  /** The seq of the first frame naming it (queued or started); null: refused, never admitted. */
  readonly admittedAt: number | null
}

export interface Simulation {
  readonly session: SessionId
  readonly epoch: Epoch
  /** Frame k (1-based) is `frames[k - 1]`. */
  readonly frames: readonly EventFrame[]
  /** The server's live state after k frames. */
  readonly states: readonly LiveState[]
  /** The messages the server had stored after k frames, oldest first. */
  readonly logs: readonly (readonly Message[])[]
  readonly sends: readonly Send[]
  /** Every assistant message's whole text, streamed or stored. */
  readonly finals: ReadonlyMap<string, { readonly text: string; readonly reasoning: string }>
  /** The thread a client that saw every frame and read every page draws. */
  readonly expected: readonly Row[]
  readonly lastSession: Session | null
}

/** Texts from a tiny alphabet, so prompts, replies and notices collide (one has a non-BMP character). */
export const word = fc.constantFrom('yes', 'ok', 'Done.', 'é😀')
const words = fc.array(word, { minLength: 0, maxLength: 3 }).map(ws => ws.join(' '))
const reply = fc.record({ reasoning: words, text: words, cuts: fc.array(fc.nat(12), { maxLength: 4 }) })
const tool: fc.Arbitrary<ToolSpec> = fc.record({
  name: fc.constantFrom('terminal', 'read'),
  result: word,
  isError: fc.boolean(),
  ask: fc.constantFrom('none', 'none', 'approval', 'clarify', 'secret'),
  progress: fc.nat(2),
})

export const turnSpec: fc.Arbitrary<TurnSpec> = fc.record({
  prompt: word,
  attach: fc.boolean(),
  mine: fc.boolean(),
  queued: fc.boolean(),
  steer: fc.boolean(),
  notice: fc.boolean(),
  rounds: fc.array(
    fc.record({
      reasoning: words,
      text: words,
      cuts: fc.array(fc.nat(12), { maxLength: 4 }),
      tools: fc.array(tool, { minLength: 1, maxLength: 2 }),
    }),
    { maxLength: 2 },
  ),
  final: reply,
  end: fc.constantFrom('answered', 'answered', 'failed', 'interrupted'),
  breakAt: fc.nat(12),
})

export interface RewindSpec {
  /** After this turn ends (modulo the turn count)... */
  readonly after: number
  /** ...take back from this earlier turn's prompt on (modulo `after + 1`). */
  readonly to: number
}

export interface ConversationSpec {
  readonly turns: readonly TurnSpec[]
  readonly refused: readonly string[]
  /** A `sessions.rewind` between two turns (edit, restore, regenerate); null: none. */
  readonly rewind?: RewindSpec | null
}

export const conversation: fc.Arbitrary<ConversationSpec> = fc.record({
  turns: fc.array(turnSpec, { minLength: 1, maxLength: 4 }),
  refused: fc.array(word, { maxLength: 2 }),
  rewind: fc.option(fc.record({ after: fc.nat(3), to: fc.nat(3) }), { freq: 2, nil: null }),
})

export const ids = {
  session: 'sess' as SessionId,
  epoch: 'e1' as Epoch,
  request: (i: number) => `r${i}` as RequestId,
  steer: (i: number) => `s${i}` as RequestId,
  refused: (k: number) => `x${k}` as RequestId,
  turn: (i: number) => `t${i}` as TurnId,
  reply: (i: number, k: number) => `a${i}.${k}` as MessageId,
  result: (i: number, k: number, j: number) => `m${i}.${k}.${j}` as MessageId,
  /** Providers reuse call ids across replies (b5f606f161): pairing must be by message. */
  call: (j: number) => `call_${j}` as ToolCallId,
  prompt: (i: number, k: number, j: number) => `p${i}.${k}.${j}` as PromptId,
  attachment: (i: number) => `f${i}` as AttachmentId,
}

const usage = {
  input_tokens: 0,
  output_tokens: 0,
  cache_read_tokens: 0,
  cache_write_tokens: 0,
  reasoning_tokens: 0,
  api_calls: 0,
  cost_usd: null,
  context_tokens: 0,
  prompt_tokens: 0,
  model_seconds: 0,
}

/**
 * The live state after `event`: `hermes.rpc.live.streams.project`, written again, with one change:
 * `turn.started` stores the user's message, so it moves `last_message` ("the newest stored
 * message", as `LiveState` documents it). The server's `project` does not, which leaves a reset
 * taken before a turn's first reply is stored naming the previous message as the newest.
 */
export const project = (state: LiveState, event: Event): LiveState => {
  const turn = state.turn
  const onTurn = (edit: (live: LiveTurn) => LiveTurn): LiveState =>
    turn === null ? state : { ...state, turn: edit(turn) }
  switch (event.kind) {
    case 'turn.started':
      return {
        ...state,
        turn: {
          id: event.turn,
          request: event.request,
          started_at: event.message.created_at,
          phase: 'requesting',
          messages: [],
          tools: [],
          stopping: false,
        },
        queue: state.queue.filter(q => q.request !== event.request),
        last_message: event.message.id,
      }
    case 'turn.finished':
      return { ...state, turn: null }
    case 'turn.phase':
      return onTurn(live => ({ ...live, phase: event.phase }))
    case 'turn.stopping':
      return onTurn(live => ({ ...live, stopping: true }))
    case 'message.started':
      return onTurn(live => ({
        ...live,
        messages: [...live.messages, { id: event.message, text: '', reasoning: '' }],
      }))
    case 'text.delta':
    case 'reasoning.delta':
      return onTurn(live => ({
        ...live,
        messages: live.messages.map(m => {
          if (m.id !== event.message) return m
          const field = event.kind === 'text.delta' ? 'text' : 'reasoning'
          const cps = Array.from(m[field])
          if (event.offset > cps.length) return m
          const chunk = Array.from(event.text)
          const merged = [
            ...cps.slice(0, event.offset),
            ...chunk,
            ...cps.slice(event.offset + chunk.length),
          ].join('')
          return { ...m, [field]: merged }
        }),
      }))
    case 'tool.started':
      return onTurn(live => ({
        ...live,
        tools: [
          ...live.tools,
          {
            call: event.call,
            message: event.message,
            name: event.name,
            arguments: event.arguments,
            status: 'running',
            progress: '',
            end: null,
            preview: event.preview,
            labels: event.labels,
            started_at: event.started_at,
          },
        ],
      }))
    case 'tool.progress':
    case 'tool.finished':
      return onTurn(live => ({
        ...live,
        tools: live.tools.map(t =>
          t.call !== event.call
            ? t
            : event.kind === 'tool.progress'
              ? { ...t, progress: event.text }
              : { ...t, status: event.is_error ? 'error' : 'done' },
        ),
      }))
    case 'message.committed':
      return {
        ...state,
        turn:
          turn === null ? null : { ...turn, messages: turn.messages.filter(m => m.id !== event.message.id) },
        last_message: event.message.id,
      }
    case 'prompt.opened':
      return { ...state, prompts: [...state.prompts, event.prompt] }
    case 'prompt.closed':
      return { ...state, prompts: state.prompts.filter(p => p.id !== event.prompt) }
    case 'queue.changed':
      return { ...state, queue: event.queue }
    case 'history.rewound':
      return { ...state, last_message: event.last_message }
    default:
      return state
  }
}

/** `text` cut at `cuts` (code points), each piece with its offset. */
export const chunks = (text: string, cuts: readonly number[]): { offset: number; text: string }[] => {
  const cps = Array.from(text)
  if (cps.length === 0) return []
  const points = [...new Set(cuts.map(c => c % cps.length))].filter(p => p > 0).toSorted((a, b) => a - b)
  const bounds = [0, ...points, cps.length]
  const out: { offset: number; text: string }[] = []
  for (let i = 0; i + 1 < bounds.length; i++) {
    const from = bounds[i] ?? 0
    const to = bounds[i + 1] ?? cps.length
    out.push({ offset: from, text: cps.slice(from, to).join('') })
  }
  return out
}

interface ToolDraft {
  key: string
  call: ToolCallId
  name: string
  arguments: string
  status: ToolView['status']
  end: ToolView['end']
  result: string | null
}

type AssistantDraft = Omit<Extract<Row, { kind: 'assistant' }>, 'tools'>
type Draft =
  | Exclude<Row, { kind: 'assistant' }>
  | { readonly kind: 'assistant'; readonly row: AssistantDraft; readonly tools: ToolDraft[] }

const promptFor = (kind: Prompt['kind'], id: PromptId, turn: TurnId, call: ToolCallId): Prompt => {
  switch (kind) {
    case 'approval':
      return {
        kind,
        id,
        turn,
        call,
        title: 'Run this command?',
        detail: 'ls',
        choices: ['once', 'deny'],
        expires_at: null,
      }
    case 'clarify':
      return {
        kind,
        id,
        turn,
        call,
        questions: [{ id: 'q0', question: 'Which?', choices: ['yes', 'ok'], multi_select: false }],
        expires_at: null,
        locked: {},
      }
    case 'secret':
      return { kind, id, turn, call, name: 'API_KEY', description: 'Done.' }
  }
}

const userDraft = (message: Message, text: string, attachments: readonly Attachment[]): Draft => ({
  kind: 'user',
  key: message.id,
  id: message.id,
  text,
  attachments: attachments.map(a => ({ id: a.id, name: a.name, mime: a.mime })),
  pending: false,
  at: message.created_at,
})

/** The turn broke (failed or interrupted) at this checkpoint: the countdown reached zero. */
class Checkpoints {
  private left: number
  constructor(turn: TurnSpec) {
    this.left = turn.end === 'answered' ? -1 : turn.breakAt
  }
  hit(): boolean {
    if (this.left < 0) return false
    this.left -= 1
    return this.left === -1
  }
}

/** The server for one generated conversation: it emits frames and keeps its state and log. */
class Server {
  readonly frames: EventFrame[] = []
  readonly states: LiveState[] = [
    { session: ids.session, turn: null, queue: [], held: false, lost: [], prompts: [], last_message: null },
  ]
  readonly logs: (readonly Message[])[] = [[]]
  log: readonly Message[] = []
  readonly drafts: Draft[] = []
  readonly finals = new Map<string, { text: string; reasoning: string }>()
  readonly admitted = new Map<RequestId, number>()
  lastSession: Session | null = null

  constructor(private readonly turns: readonly TurnSpec[]) {}

  state(): LiveState {
    return this.states.at(-1) ?? (this.states[0] as LiveState)
  }

  emit(event: Event): number {
    const seq = this.frames.length + 1
    this.frames.push({ session: ids.session, epoch: ids.epoch, seq, event })
    this.states.push(project(this.state(), event))
    if (event.kind === 'turn.started' || event.kind === 'message.committed')
      this.log = [...this.log, event.message]
    if (event.kind === 'history.rewound') this.log = this.log.filter(m => !event.removed.includes(m.id))
    this.logs.push(this.log)
    return seq
  }

  inputOf(i: number): QueuedInput {
    const turn = this.turns[i]
    return {
      request: ids.request(i),
      text: turn?.prompt ?? '',
      mode: 'queue',
      attachments: turn?.attach === true ? [attachmentOf(i)] : [],
      held: false,
    }
  }

  userMessage(id: RequestId, text: string, attachments: readonly Attachment[]): Message {
    const parts = attachments.map((a): Part => ({
      kind: 'attachment',
      attachment: a.id,
      name: a.name,
      mime: a.mime,
    }))
    return {
      id: id as string as MessageId,
      role: 'user',
      parts: [{ kind: 'text', text }, ...parts],
      created_at: 1000 + this.frames.length,
      display_kind: null,
      widget: null,
    }
  }
}

/** One turn as `_live.TurnHost` and `_agent._Relay` emit it. */
class TurnRun {
  private readonly id: TurnId
  private readonly checkpoints: Checkpoints

  constructor(
    private readonly server: Server,
    private readonly i: number,
    private readonly turn: TurnSpec,
    private readonly next: TurnSpec | undefined = undefined,
  ) {
    this.id = ids.turn(i)
    this.checkpoints = new Checkpoints(turn)
  }

  static of(server: Server, turns: readonly TurnSpec[], i: number): TurnRun | null {
    const turn = turns[i]
    return turn === undefined ? null : new TurnRun(server, i, turn, turns[i + 1])
  }

  run(): void {
    this.start()
    for (const [k, round] of this.turn.rounds.entries()) {
      if (k === 0 && this.turn.notice) this.notice()
      const id = ids.reply(this.i, k)
      if (!this.stream(id, round)) return
      const drafts = this.commit(id, round, round.tools)
      this.server.emit({ kind: 'turn.phase', turn: this.id, phase: 'tools' })
      for (const [j, t] of round.tools.entries()) if (!this.tool(k, j, id, t, drafts[j])) return
      if (k === 0 && this.turn.steer) this.steer()
    }
    if (this.turn.rounds.length === 0 && this.turn.notice) this.notice()
    const last = ids.reply(this.i, this.turn.rounds.length)
    if (!this.stream(last, this.turn.final)) return
    this.commit(last, this.turn.final, [])
    this.end('answered', null)
  }

  private start(): void {
    const { server } = this
    const input = server.inputOf(this.i)
    if (this.turn.queued && this.i > 0) {
      server.emit({
        kind: 'queue.changed',
        held: false,
        lost: [],
        queue: server.state().queue.filter(q => q.request !== input.request),
      })
    }
    const user = server.userMessage(input.request, input.text, input.attachments)
    const seq = server.emit({ kind: 'turn.started', turn: this.id, request: input.request, message: user })
    if (!server.admitted.has(input.request)) server.admitted.set(input.request, seq)
    server.drafts.push(userDraft(user, input.text, input.attachments))
  }

  private end(outcome: TurnOutcome, open: PromptId | null): void {
    const { server } = this
    if (this.next?.queued === true) {
      const queued = server.inputOf(this.i + 1)
      server.admitted.set(
        queued.request,
        server.emit({
          kind: 'queue.changed',
          held: false,
          lost: [],
          queue: [...server.state().queue, queued],
        }),
      )
    }
    if (outcome === 'interrupted') server.emit({ kind: 'turn.stopping', turn: this.id })
    if (open !== null)
      server.emit({ kind: 'prompt.closed', prompt: open, outcome: 'withdrawn', reason: 'turn_ended' })
    const error = outcome === 'failed' ? 'The model call failed (boom).' : null
    server.emit({
      kind: 'turn.finished',
      turn: this.id,
      request: server.inputOf(this.i).request,
      outcome,
      error,
      usage,
      failure: null,
      stopped_by: outcome === 'interrupted' ? 'user' : 'nobody',
      withheld: false,
    })
    if (outcome !== 'answered')
      server.drafts.push({
        kind: 'turn-end',
        key: `end:${this.id}`,
        turn: this.id,
        outcome,
        error,
        failure: null,
        at: null,
      })
    server.lastSession = sessionAt(this.i, server.log.length)
    server.emit({ kind: 'session.updated', session: server.lastSession })
  }

  private broken(open: PromptId | null): false {
    this.end(this.turn.end === 'interrupted' ? 'interrupted' : 'failed', open)
    return false
  }

  /** Stream a reply; false when the turn broke during it (the reply is then never stored). */
  private stream(id: MessageId, r: ReplySpec): boolean {
    const { server } = this
    server.finals.set(id, { text: r.text, reasoning: r.reasoning })
    server.emit({ kind: 'message.started', turn: this.id, message: id })
    server.emit({ kind: 'turn.phase', turn: this.id, phase: 'requesting' })
    const streamed = { reasoning: '', text: '' }
    const unsaved = (): false => {
      server.drafts.push({
        kind: 'assistant',
        row: { kind: 'assistant', key: id, ...streamed, state: 'unsaved', at: null },
        tools: [],
      })
      return this.broken(null)
    }
    if (this.checkpoints.hit()) return unsaved()
    for (const channel of ['reasoning', 'text'] as const) {
      for (const piece of chunks(r[channel], r.cuts)) {
        const kind = channel === 'text' ? 'text.delta' : 'reasoning.delta'
        server.emit({ kind, message: id, offset: piece.offset, text: piece.text })
        streamed[channel] += piece.text
        if (this.checkpoints.hit()) return unsaved()
      }
    }
    return true
  }

  private commit(id: MessageId, r: ReplySpec, tools: readonly ToolSpec[]): ToolDraft[] {
    const calls = tools.map((t, j): Part => ({
      kind: 'tool_call',
      call: ids.call(j),
      name: t.name,
      arguments: `{"n":${j}}`,
    }))
    const parts: Part[] = [
      ...(r.reasoning === '' ? [] : [{ kind: 'reasoning' as const, text: r.reasoning }]),
      ...(r.text === '' ? [] : [{ kind: 'text' as const, text: r.text }]),
      ...calls,
    ]
    const message: Message = {
      id,
      role: 'assistant',
      parts,
      created_at: 1000 + this.server.frames.length,
      display_kind: null,
      widget: null,
    }
    this.server.emit({ kind: 'message.committed', message, turn: this.id })
    const drafts = tools.map((t, j): ToolDraft => ({
      key: `${id}/${ids.call(j)}`,
      call: ids.call(j),
      name: t.name,
      arguments: `{"n":${j}}`,
      status: 'cancelled',
      end: null,
      result: null,
    }))
    const row: AssistantDraft = {
      kind: 'assistant',
      key: id,
      reasoning: r.reasoning,
      text: r.text,
      state: 'stored',
      at: message.created_at,
    }
    this.server.drafts.push({ kind: 'assistant', row, tools: drafts })
    return drafts
  }

  /** Run one tool call; false when the turn broke while its question was open. */
  private tool(k: number, j: number, caller: MessageId, t: ToolSpec, draft: ToolDraft | undefined): boolean {
    const { server } = this
    const call = ids.call(j)
    server.emit({
      kind: 'tool.started',
      turn: this.id,
      message: caller,
      call,
      name: t.name,
      arguments: `{"n":${j}}`,
      preview: null,
      labels: [],
      started_at: 1000 + server.frames.length,
    })
    if (t.ask !== 'none') {
      const prompt = promptFor(t.ask, ids.prompt(this.i, k, j), this.id, call)
      server.emit({ kind: 'prompt.opened', prompt })
      if (this.checkpoints.hit()) return this.broken(prompt.id)
      server.emit({ kind: 'prompt.closed', prompt: prompt.id, outcome: 'answered', reason: null })
    }
    for (let p = 0; p < t.progress; p++) server.emit({ kind: 'tool.progress', call, text: `step ${p}` })
    const result = ids.result(this.i, k, j)
    const end = t.isError ? 'failed' : 'succeeded'
    const part: Part = {
      kind: 'tool_result',
      edits: [],
      call,
      name: t.name,
      content: t.result,
      is_error: t.isError,
      end,
      ending: null,
    }
    const message: Message = {
      id: result,
      role: 'tool',
      parts: [part],
      created_at: 1000 + server.frames.length,
      display_kind: null,
      widget: null,
    }
    server.emit({ kind: 'message.committed', message, turn: this.id })
    if (draft !== undefined) {
      draft.status = t.isError ? 'error' : 'done'
      draft.end = end
      draft.result = t.result
    }
    server.emit({
      kind: 'tool.finished',
      call,
      is_error: t.isError,
      result,
      end,
      duration_s: null,
      refused_by: null,
    })
    return true
  }

  /** A steer: queued, taken at the tool boundary, stored before the next model call. */
  private steer(): void {
    const { server } = this
    const request = ids.steer(this.i)
    const queued: QueuedInput = {
      request,
      text: this.turn.prompt,
      mode: 'steer',
      attachments: [],
      held: false,
    }
    server.admitted.set(
      request,
      server.emit({ kind: 'queue.changed', held: false, lost: [], queue: [queued, ...server.state().queue] }),
    )
    server.emit({
      kind: 'queue.changed',
      held: false,
      lost: [],
      queue: server.state().queue.filter(q => q.request !== request),
    })
    const message = server.userMessage(request, this.turn.prompt, [])
    server.emit({ kind: 'message.committed', message, turn: this.id })
    server.drafts.push(userDraft(message, this.turn.prompt, []))
  }

  private notice(): void {
    const text = 'Done.'
    const id = `n${this.server.frames.length}` as NoticeId
    this.server.emit({ kind: 'notice', id, level: 'warning', text })
    this.server.drafts.push({
      kind: 'notice',
      key: `notice:${id}`,
      origin: 'server',
      level: 'warning',
      text,
      command: null,
    })
  }
}

const sendsOf = (
  server: Server,
  spec: { readonly turns: readonly TurnSpec[]; readonly refused: readonly string[] },
): Send[] => [
  ...spec.turns.flatMap((turn, i): Send[] => {
    const input = server.inputOf(i)
    const own: Send = { ...input, mine: turn.mine, admittedAt: server.admitted.get(input.request) ?? null }
    const steered = server.admitted.get(ids.steer(i))
    if (steered === undefined) return [own]
    return [
      own,
      { request: ids.steer(i), text: turn.prompt, attachments: [], mine: turn.mine, admittedAt: steered },
    ]
  }),
  ...spec.refused.map((text, k): Send => ({
    request: ids.refused(k),
    text,
    attachments: [],
    mine: true,
    admittedAt: null,
  })),
]

/** Emit the frames the server emits for `spec`, keeping its state, its log and the thread to expect. */
export const simulate = (spec: ConversationSpec): Simulation => {
  const server = new Server(spec.turns)
  const rewind = spec.rewind ?? null
  const after = rewind === null ? -1 : rewind.after % spec.turns.length
  spec.turns.forEach((_, i) => {
    TurnRun.of(server, spec.turns, i)?.run()
    // A rewind is refused while a turn runs, and a queued prompt starts the moment one ends.
    if (rewind !== null && i === after && spec.turns[i + 1]?.queued !== true)
      rewindTo(server, ids.request(rewind.to % (after + 1)))
  })
  const expected = server.drafts.map((d): Row =>
    d.kind === 'assistant' ? { ...d.row, tools: d.tools.map(t => ({ ...t, progress: '' })) } : d,
  )
  const { frames, states, logs, finals, lastSession } = server
  return {
    session: ids.session,
    epoch: ids.epoch,
    frames,
    states,
    logs,
    sends: sendsOf(server, spec),
    finals,
    expected,
    lastSession,
  }
}

/**
 * `sessions.rewind{through: request}` as `hermes.rpc` answers it: the user message and everything
 * stored after it leave (`history.rewound`); a client draws the conversation up to the row before.
 */
const rewindTo = (server: Server, request: RequestId): void => {
  const at = server.log.findIndex(m => m.id === (request as string))
  if (at < 0) return
  const removed = server.log.slice(at).map(m => m.id)
  server.emit({ kind: 'history.rewound', removed, last_message: server.log[at - 1]?.id ?? null })
  const cut = server.drafts.findIndex(d => d.kind === 'user' && d.key === (request as string))
  if (cut >= 0) server.drafts.splice(cut)
}

const attachmentOf = (i: number): Attachment => ({
  id: ids.attachment(i),
  name: `f${i}.png`,
  mime: 'image/png',
  size: 1,
})

export const sessionAt = (i: number, count: number): Session => ({
  id: ids.session,
  title: `turn ${i}`,
  source: 'desktop',
  model: null,
  provider: null,
  started_at: 0,
  last_active_at: i,
  message_count: count,
  preview: '',
  pinned: false,
  archived: false,
  unread: false,
  project: null,
  parent: null,
  cwd: null,
  usage,
  ended: false,
  system_prompt_chars: null,
  title_source: null,
  first_branch_message: null,
  reasoning: null,
})

/** What `sessions.messages{before, limit}` answers after k frames; null: `before` is not stored yet. */
export const pageAt = (
  sim: Simulation,
  k: number,
  before: MessageId | null,
  limit: number,
): MessagePage | null => {
  const held = sim.logs[k] ?? sim.logs.at(-1) ?? []
  const end = before === null ? held.length : held.findIndex(m => m.id === before)
  if (end < 0) return null
  const messages = held.slice(Math.max(0, end - limit), end)
  return { messages, more: end - messages.length > 0 }
}
