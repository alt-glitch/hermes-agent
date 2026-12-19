/**
 * The pure transcript reducer. Inputs: the session stream's frames (as `WireClient.follow`
 * delivers them), pages from `sessions.messages`, and three local actions (a prompt drawn at
 * Enter, a refused send, a client notice).
 *
 * Every input is idempotent, and a replayed old event never undoes a newer one:
 * - stored messages are immutable and merged by id; a stored message supersedes what its deltas
 *   drew (T1, T2);
 * - a delta writes at its code-point offset, as the server's live state does, so a repeat is a
 *   no-op and a delta past a gap is dropped until the stored row fills it (T2);
 * - a page only adds: it joins the runs it overlaps and never removes a row (T3, T4);
 * - busy, cards and queue mirror the server's live state; `reset` replaces them, and settled
 *   turns and prompts are remembered so a replay cannot revive them (T8, T12).
 */

import type {
  Attachment,
  Event,
  EventFrame,
  HistoryRewound,
  LiveState,
  Message,
  MessageId,
  MessagePage,
  PromptClosed,
  PromptOpened,
  RequestId,
  SessionId,
  ToolFinished,
  ToolProgress,
  ToolStarted,
  TurnFinished,
  TurnId,
} from '@hermes/wire'

import {
  isPlaced,
  mergeStretch,
  messageOf,
  placedIds,
  placeNewest,
  placeReset,
  requestOf,
  withoutIds,
} from './order'
import type {
  Body,
  Extra,
  LiveTurnMirror,
  NoticeLevel,
  PageRead,
  PendingPrompt,
  Placed,
  RowKey,
  StreamingReply,
  Transcript,
} from './types'
import { anchors, childrenOf } from './view'

export const emptyTranscript = (session: SessionId): Transcript => ({
  session,
  stored: new Map(),
  turnOf: new Map(),
  runs: [],
  tip: null,
  extras: new Map(),
  pending: new Map(),
  turn: null,
  queue: [],
  held: false,
  prompts: [],
  closed: new Set(),
  ended: new Set(),
  header: null,
  nextOrder: 0,
  removed: new Set(),
  generation: 0,
})

const codePoints = (text: string): number => {
  let n = 0
  for (const _ of text) n += 1
  return n
}

const body = (text: string): Body => ({ text, length: codePoints(text) })

/** Write `chunk` at code-point `offset`, as the server's live state does. */
const writeAt = (current: Body, offset: number, chunk: string): Body => {
  if (chunk.length === 0 || offset > current.length) return current
  if (offset === current.length)
    return { text: current.text + chunk, length: current.length + codePoints(chunk) }
  const held = Array.from(current.text)
  const added = Array.from(chunk)
  const merged = [...held.slice(0, offset), ...added, ...held.slice(offset + added.length)]
  const text = merged.join('')
  return text === current.text ? current : { text, length: merged.length }
}

const withExtra = (t: Transcript, row: Extra, after: RowKey | null): Transcript => {
  const extras = new Map(t.extras)
  extras.set(row.key, { row, after, order: t.nextOrder })
  return { ...t, extras, nextOrder: t.nextOrder + 1 }
}

/** A row the live stream created: it follows the stream's newest row and becomes it. */
const liveExtra = (t: Transcript, row: Extra): Transcript => ({ ...withExtra(t, row, t.tip), tip: row.key })

/** A tool row a page sent as a preview (`ToolResultPart.cut`). */
const previewed = (message: Message): boolean =>
  message.parts.some(part => part.kind === 'tool_result' && part.cut !== null)

/**
 * The first content stored under an id stays, but for a preview: the same row whole (the live
 * `message.committed`, a `sessions.message` read) replaces it, and a preview never replaces a whole
 * row (main keeps the full output it holds through a later page's preview, eb71d3299b).
 */
const storeContent = (t: Transcript, messages: readonly Message[], turn: TurnId | null): Transcript => {
  const fresh = messages.filter(m => {
    if (t.removed.has(m.id)) return false
    const held = t.stored.get(m.id)
    return held === undefined || (previewed(held) && !previewed(m))
  })
  const named = turn !== null && messages.some(m => t.turnOf.get(m.id) !== turn)
  if (fresh.length === 0 && !named) return t
  const stored = new Map(t.stored)
  for (const message of fresh) stored.set(message.id, message)
  const turnOf = new Map(t.turnOf)
  if (turn !== null) for (const message of messages) turnOf.set(message.id, turn)
  return { ...t, stored, turnOf }
}

/** Drop what a placed, stored message supersedes: its live or unsaved copy, its drawn prompt. */
const settlePlaced = (t: Transcript, ids: Iterable<MessageId>): Transcript => {
  let extras: Map<RowKey, Placed> | null = null
  let pending: Map<RequestId, PendingPrompt> | null = null
  for (const id of ids) {
    if (!t.stored.has(id)) continue
    if (t.extras.has(id)) (extras ??= new Map(t.extras)).delete(id)
    const request = requestOf(id)
    if (t.pending.has(request)) (pending ??= new Map(t.pending)).delete(request)
  }
  if (extras === null && pending === null) return t
  return { ...t, extras: extras ?? t.extras, pending: pending ?? t.pending }
}

/**
 * The live stream reached `key`, which a page that ran ahead of it may already have placed: it
 * becomes the stream's newest row, unless it is behind it (a replayed event).
 */
const advance = (t: Transcript, key: RowKey): Transcript => {
  const order = anchors(t)
  return order.indexOf(key) > (t.tip === null ? -1 : order.indexOf(t.tip)) ? { ...t, tip: key } : t
}

/** The live stream stored `id`: it is the newest message. */
const placeLive = (t: Transcript, id: MessageId): Transcript => {
  if (isPlaced(t.runs, id)) return advance(t, id)
  return settlePlaced({ ...t, runs: placeNewest(t.runs, id, t.generation), tip: id }, [id])
}

/** A replayed frame about a message a rewind took back changes nothing (T3). */
const commit = (t: Transcript, message: Message, turn: TurnId | null): Transcript =>
  t.removed.has(message.id) ? t : placeLive(storeContent(t, [message], turn), message.id)

/**
 * Take stored messages back (a rewind, or a reset or page that shows they are gone): they leave
 * the order and the content, with every client row placed after one of them, and are remembered
 * so nothing read before the rewind brings them back.
 */
const forget = (t: Transcript, ids: readonly MessageId[]): Transcript => {
  if (ids.length === 0) return t
  const gone = new Set<RowKey>(ids)
  for (let grew = true; grew;) {
    grew = false
    for (const [key, entry] of t.extras)
      if (!gone.has(key) && entry.after !== null && gone.has(entry.after)) {
        gone.add(key)
        grew = true
      }
  }
  const removed = new Set([...t.removed, ...gone])
  const stored = new Map(t.stored)
  const turnOf = new Map(t.turnOf)
  for (const id of ids) {
    stored.delete(id)
    turnOf.delete(id)
  }
  const next: Transcript = {
    ...t,
    removed,
    stored,
    turnOf,
    runs: withoutIds(t.runs, new Set(ids)),
    extras: new Map([...t.extras].filter(([key]) => !gone.has(key))),
    pending: new Map([...t.pending].filter(([request]) => !removed.has(messageOf(request)))),
  }
  return t.tip !== null && gone.has(t.tip) ? { ...next, tip: anchors(next).at(-1) ?? null } : next
}

const editTurn = (t: Transcript, turn: TurnId, edit: (live: LiveTurnMirror) => LiveTurnMirror): Transcript =>
  t.turn === null || t.turn.id !== turn ? t : { ...t, turn: edit(t.turn) }

const startTurn = (t: Transcript, event: Extract<Event, { kind: 'turn.started' }>): Transcript => {
  const placed = commit(t, event.message, event.turn)
  if (placed.ended.has(event.turn) || placed.turn?.id === event.turn) return placed
  return {
    ...placed,
    turn: {
      id: event.turn,
      request: event.request,
      startedAt: event.message.created_at,
      phase: 'requesting',
      stopping: false,
      tools: [],
    },
    queue: placed.queue.filter(input => input.request !== event.request),
  }
}

const startMessage = (t: Transcript, turn: TurnId, id: MessageId): Transcript => {
  if (t.turn?.id !== turn) return t
  if (isPlaced(t.runs, id)) return advance(t, id)
  if (t.extras.has(id)) return t
  return liveExtra(t, { kind: 'streaming', key: id, turn, text: body(''), reasoning: body('') })
}

const delta = (
  t: Transcript,
  id: MessageId,
  channel: 'text' | 'reasoning',
  offset: number,
  chunk: string,
): Transcript => {
  const entry = t.extras.get(id)
  if (entry?.row.kind !== 'streaming') return t
  const before = entry.row[channel]
  const after = writeAt(before, offset, chunk)
  if (after === before) return t
  const row: StreamingReply =
    channel === 'text' ? { ...entry.row, text: after } : { ...entry.row, reasoning: after }
  const extras = new Map(t.extras)
  extras.set(id, { ...entry, row })
  return { ...t, extras }
}

const toolEvent = (t: Transcript, event: ToolStarted | ToolProgress | ToolFinished): Transcript => {
  switch (event.kind) {
    case 'tool.started':
      return editTurn(t, event.turn, live =>
        live.tools.some(tool => tool.message === event.message && tool.call === event.call)
          ? live
          : {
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
            },
      )
    case 'tool.progress':
    case 'tool.finished': {
      const live = t.turn
      const at = live?.tools.findLastIndex(tool => tool.call === event.call) ?? -1
      const tool = live?.tools[at]
      if (live === null || tool === undefined || tool.status !== 'running') return t
      const next =
        event.kind === 'tool.progress'
          ? { ...tool, progress: event.text }
          : { ...tool, status: event.is_error ? ('error' as const) : ('done' as const), end: event.end }
      return { ...t, turn: { ...live, tools: live.tools.with(at, next) } }
    }
    default: {
      const exhaustive: never = event
      return exhaustive
    }
  }
}

/** Replies of `turn` still streaming become unsaved: the turn is over and they were not stored. */
const settleReplies = (t: Transcript, keep: (reply: StreamingReply) => boolean): Transcript => {
  let extras: Map<RowKey, Placed> | null = null
  for (const [key, entry] of t.extras) {
    if (entry.row.kind !== 'streaming' || keep(entry.row)) continue
    const { text, reasoning } = entry.row
    ;(extras ??= new Map(t.extras)).set(key, {
      ...entry,
      row: { kind: 'unsaved', key: entry.row.key, text: text.text, reasoning: reasoning.text },
    })
  }
  return extras === null ? t : { ...t, extras }
}

const finishTurn = (t: Transcript, event: TurnFinished): Transcript => {
  // A replayed end changes nothing: its row may have left with a rewind since.
  if (t.ended.has(event.turn)) return t
  const ended = new Set(t.ended).add(event.turn)
  const turn = t.turn?.id === event.turn ? null : t.turn
  const settled = settleReplies({ ...t, ended, turn }, reply => reply.turn !== event.turn)
  const key = `end:${event.turn}`
  if ((event.outcome === 'answered' && event.error === null) || settled.extras.has(key)) return settled
  return liveExtra(settled, {
    kind: 'turn-end',
    key,
    turn: event.turn,
    outcome: event.outcome,
    error: event.error,
    failure: event.failure,
    at: null,
  })
}

/** When this window learned `turn` ended (its end row's time, for the failure card); idempotent. */
export const stampEnd = (t: Transcript, turn: TurnId, at: number): Transcript => {
  const key = `end:${turn}`
  const entry = t.extras.get(key)
  if (entry?.row.kind !== 'turn-end' || entry.row.at !== null) return t
  return { ...t, extras: new Map(t.extras).set(key, { ...entry, row: { ...entry.row, at } }) }
}

const promptEvent = (t: Transcript, event: PromptOpened | PromptClosed): Transcript => {
  if (event.kind === 'prompt.opened') {
    const id = event.prompt.id
    if (t.closed.has(id) || t.prompts.some(p => p.id === id)) return t
    return { ...t, prompts: [...t.prompts, event.prompt] }
  }
  const prompts = t.prompts.filter(p => p.id !== event.prompt)
  return {
    ...t,
    prompts,
    closed: t.closed.has(event.prompt) ? t.closed : new Set(t.closed).add(event.prompt),
  }
}

/** The newest row reachable from `key` through rows placed after it. */
const lastDescendant = (t: Transcript, key: RowKey | null): RowKey | null => {
  const children = childrenOf(t, placedIds(t.runs))
  let at = key
  for (let next = children.get(at)?.at(-1); next !== undefined; next = children.get(at)?.at(-1))
    at = next.row.key
  return at
}

const mirror = (t: Transcript, state: LiveState): Transcript => {
  const live = state.turn
  const open = new Set(state.prompts.map(p => p.id))
  const closed = new Set(t.closed)
  for (const prompt of t.prompts) if (!open.has(prompt.id)) closed.add(prompt.id)
  const ended = t.turn !== null && t.turn.id !== live?.id ? new Set(t.ended).add(t.turn.id) : t.ended
  return {
    ...t,
    turn:
      live === null
        ? null
        : {
            id: live.id,
            request: live.request,
            startedAt: live.started_at,
            phase: live.phase,
            stopping: live.stopping,
            tools: live.tools,
          },
    queue: state.queue,
    held: state.held,
    prompts: state.prompts.filter(p => !closed.has(p.id)),
    closed,
    ended,
  }
}

/**
 * Replace the live state. Stored rows stay; replies not live any more are kept as unsaved; the
 * live turn's replies follow `last_message`, the newest stored row (T3, T8, T12).
 */
const reset = (t: Transcript, state: LiveState | null): Transcript => {
  if (state === null) return t
  const live = state.turn?.messages ?? []
  const liveIds = new Set<RowKey>(live.map(m => m.id))
  const generation = t.generation + 1
  const placed = placeReset(t.runs, state.last_message, generation)
  // A prompt the server admitted and neither runs nor queues is stored (pages place it) or was
  // taken back since: either way its drawn copy has done its job.
  const waiting = new Set([state.turn?.request, ...state.queue.map(q => q.request)])
  const pending = new Map([...t.pending].filter(([request, p]) => !p.admitted || waiting.has(request)))
  const settled = settleReplies(
    forget({ ...t, runs: placed.runs, generation, pending }, placed.removed),
    () => false,
  )
  const extras = new Map(settled.extras)
  for (const id of liveIds) extras.delete(id)
  let next: Transcript = { ...settled, extras }
  next = { ...next, tip: lastDescendant(next, state.last_message) }
  const turn = state.turn
  for (const message of live) {
    if (turn === null || isPlaced(next.runs, message.id)) continue
    next = liveExtra(next, {
      kind: 'streaming',
      key: message.id,
      turn: turn.id,
      text: body(message.text),
      reasoning: body(message.reasoning),
    })
  }
  return mirror(next, state)
}

/** The end of the stored conversation was taken back: those rows leave; `last_message` is the newest. */
const rewound = (t: Transcript, event: HistoryRewound): Transcript => {
  // A repeat (or a replay of one already applied) took nothing back.
  if (event.removed.every(id => t.removed.has(id))) return t
  // Only what it names leaves: a page read since may already hold what the server stored after.
  // `last_message` came right before the first message that left, so where that one began a run,
  // it begins it now; held nowhere, it is the newest known row and pages read what is around it.
  const last = event.last_message
  const first = event.removed[0]
  const runs =
    last === null || isPlaced(t.runs, last)
      ? t.runs
      : t.runs.map(run => (run.ids[0] === first ? { ...run, ids: [last, ...run.ids], start: false } : run))
  const next = forget({ ...t, runs }, event.removed)
  if (last === null) {
    // An empty history is different from history we have never read. Keep
    // the known start even if a reset only showed the removed turn's tip.
    // A racing page cannot then place the next reply ahead of its prompt.
    return next.runs.length ? next : { ...next, runs: placeReset([], null, t.generation).runs }
  }
  if (isPlaced(next.runs, last)) return { ...next, tip: lastDescendant(next, last) }
  return { ...next, runs: [...next.runs, { ids: [last], start: false, seen: t.generation }] }
}

const applyEvent = (t: Transcript, event: Event): Transcript => {
  switch (event.kind) {
    case 'reset':
      return reset(t, event.state)
    case 'turn.started':
      return startTurn(t, event)
    case 'message.started':
      return startMessage(t, event.turn, event.message)
    case 'text.delta':
      return delta(t, event.message, 'text', event.offset, event.text)
    case 'reasoning.delta':
      return delta(t, event.message, 'reasoning', event.offset, event.text)
    case 'message.committed':
      return commit(t, event.message, event.turn)
    case 'turn.phase':
      return editTurn(t, event.turn, live =>
        live.phase === event.phase ? live : { ...live, phase: event.phase },
      )
    case 'turn.stopping':
      return editTurn(t, event.turn, live => (live.stopping ? live : { ...live, stopping: true }))
    case 'turn.finished':
      return finishTurn(t, event)
    case 'queue.changed':
      return { ...t, queue: event.queue, held: event.held }
    case 'session.updated':
      return { ...t, header: event.session }
    case 'notice': {
      const key = `notice:${event.id}`
      if (t.extras.has(key) || t.removed.has(key)) return t
      return liveExtra(t, {
        kind: 'notice',
        key,
        origin: 'server',
        level: event.level,
        text: event.text,
        command: null,
      })
    }
    case 'history.rewound':
      return rewound(t, event)
    case 'tool.started':
    case 'tool.progress':
    case 'tool.finished':
      return toolEvent(t, event)
    case 'prompt.opened':
    case 'prompt.closed':
      return promptEvent(t, event)
    // The server stream's events and plugin events say nothing about one transcript.
    case 'sessions.changed':
    case 'config.changed':
    case 'bot_relay.outbox.pending':
    case 'plugin.event':
    case 'delegation.changed':
    case 'process.changed':
    case 'process.output':
    case 'program.changed':
      return t
    default: {
      const exhaustive: never = event
      return exhaustive
    }
  }
}

/** One frame of this session's stream, as `WireClient.follow` delivers it. */
export const receive = (t: Transcript, frame: EventFrame): Transcript =>
  frame.session === t.session ? applyEvent(t, frame.event) : t

/**
 * A page read with `sessions.messages{before}`: content always, order where it touches a run. What
 * a rewind took back is not read again; a page read after a reset decides over runs learned before
 * it (see `mergeStretch`), and what it shows gone is forgotten.
 */
export const receivePage = (t: Transcript, read: PageRead, page: MessagePage): Transcript => {
  if (read.before !== null && t.removed.has(read.before)) return t
  const messages = page.messages.filter(m => !t.removed.has(m.id))
  const withContent = storeContent(t, messages, null)
  const ids = messages.map(m => m.id)
  const stretch = {
    ids: read.before === null ? ids : [...ids, read.before],
    start: !page.more,
    seen: read.generation,
  }
  if (stretch.ids.length === 0 && !stretch.start) return withContent
  const merged = mergeStretch(withContent.runs, stretch)
  const runs =
    merged ?? (withContent.runs.length === 0 && read.before === null ? [stretch] : withContent.runs)
  if (runs === withContent.runs) return withContent
  const now = placedIds(runs)
  const lost = [...placedIds(withContent.runs)].filter(id => !now.has(id))
  return settlePlaced(forget({ ...withContent, runs }, lost), now)
}

/** The prompt the user sent, drawn at Enter under the request id its `turn.send` carries. */
export const draw = (
  t: Transcript,
  prompt: {
    readonly request: RequestId
    readonly widget?: string
    readonly text: string
    readonly attachments: readonly Attachment[]
    readonly at?: number
  },
): Transcript => {
  const id = messageOf(prompt.request)
  if (t.pending.has(prompt.request) || isPlaced(t.runs, id) || t.removed.has(id)) return t
  const pending = new Map(t.pending)
  pending.set(prompt.request, {
    request: prompt.request,
    ...(prompt.widget ? { widget: prompt.widget } : {}),
    text: prompt.text,
    attachments: prompt.attachments,
    at: prompt.at ?? null,
    order: t.nextOrder,
    admitted: false,
  })
  return { ...t, pending, nextOrder: t.nextOrder + 1 }
}

/** A stored row read whole (`sessions.message`): it replaces the preview a page sent for it. */
export const receiveWhole = (t: Transcript, message: Message): Transcript =>
  t.stored.has(message.id) ? storeContent(t, [message], null) : t

/** The server admitted the prompt drawn under `request` (its `turn.send` receipt). Idempotent. */
export const admit = (t: Transcript, request: RequestId, turn: TurnId | null = null): Transcript => {
  const prompt = t.pending.get(request)
  if (prompt === undefined || prompt.admitted) return t
  const pending = new Map(t.pending)
  pending.set(request, { ...prompt, admitted: true, ...(turn !== null && { turn }) })
  return { ...t, pending }
}

/** The send was refused before the server admitted it: its drawn row goes (the composer keeps the text). */
export const refuse = (t: Transcript, request: RequestId): Transcript => {
  if (!t.pending.has(request) || t.stored.has(messageOf(request))) return t
  const pending = new Map(t.pending)
  pending.delete(request)
  return { ...t, pending }
}

/**
 * A line from this client, after the last row shown now (a slash command's output names its
 * `command`). Idempotent per id.
 */
export const notify = (
  t: Transcript,
  notice: {
    readonly id: string
    readonly level: NoticeLevel
    readonly text: string
    readonly command?: string
  },
): Transcript => {
  const key = `local:${notice.id}`
  if (t.extras.has(key)) return t
  const row = {
    kind: 'notice',
    key,
    origin: 'client',
    level: notice.level,
    text: notice.text,
    command: notice.command ?? null,
  } as const
  return withExtra(t, row, anchors(t).at(-1) ?? null)
}
