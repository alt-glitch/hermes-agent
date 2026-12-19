/**
 * Views derived from a transcript. Nothing here is stored: the transcript is the one copy, and
 * every list the UI draws is a function of it, so two paths that delivered the same facts draw
 * the same screen.
 */

import type {
  Message,
  MessageId,
  RequestId,
  Prompt,
  QueuedInput,
  Session,
  ToolCallId,
  ToolOutputCut,
  ToolResultPart,
  TurnId,
} from '@hermes/wire'

import { messageOf, nextPage, placedIds, requestOf } from './order'
import type {
  AssistantRow,
  AttachmentView,
  Extra,
  Paging,
  PendingPrompt,
  Placed,
  Row,
  RowKey,
  Status,
  ToolView,
  Transcript,
  UserRow,
} from './types'

const textOf = (message: Message, kind: 'text' | 'reasoning'): string =>
  message.parts.map(part => (part.kind === kind ? part.text : '')).join('')

/**
 * A steer the agent took at a tool boundary is stored wrapped in the out-of-band marker the model
 * reads (`hermes.agent`'s steer text); the user sees only their words, as in main.
 */
const STEER = /^\[OUT-OF-BAND USER MESSAGE[^\]]*\]\s*([\s\S]*?)\s*\[\/OUT-OF-BAND USER MESSAGE\]\s*$/

const userWords = (message: Message): string => {
  const text = textOf(message, 'text')
  return message.display_kind === 'steer' ? (STEER.exec(text)?.[1] ?? text) : text
}

const userFromMessage = (message: Message): UserRow => ({
  kind: 'user',
  key: message.id,
  id: message.id,
  text: userWords(message),
  ...(message.widget ? { widget: message.widget } : {}),
  attachments: message.parts.flatMap(part =>
    part.kind === 'attachment' ? [{ id: part.attachment, name: part.name, mime: part.mime }] : [],
  ),
  pending: false,
  at: message.created_at,
})

const userFromPending = (prompt: PendingPrompt): UserRow => ({
  kind: 'user',
  key: prompt.request,
  id: messageOf(prompt.request),
  text: prompt.text,
  ...(prompt.widget ? { widget: prompt.widget } : {}),
  attachments: prompt.attachments.map((a): AttachmentView => ({ id: a.id, name: a.name, mime: a.mime })),
  pending: true,
  at: prompt.at,
})

/** A stored tool result, the `tool` row holding it, and how long it is whole when that row is a preview. */
interface StoredResult {
  readonly part: ToolResultPart
  readonly message: MessageId
  readonly cut: ToolOutputCut | null
}

const cutOf = (message: Message | undefined, call: ToolCallId): ToolOutputCut | null =>
  message?.parts.find((part): part is ToolOutputCut => part.kind === 'output_cut' && part.call === call) ??
  null

/** Each tool result row answers the newest call with its id before it, within one run. */
const toolResults = (t: Transcript): ReadonlyMap<string, StoredResult> => {
  const results = new Map<string, StoredResult>()
  for (const run of t.runs) {
    const latest = new Map<ToolCallId, string>()
    for (const id of run.ids) {
      for (const part of t.stored.get(id)?.parts ?? []) {
        if (part.kind === 'tool_call') latest.set(part.call, `${id}/${part.call}`)
        const key = part.kind === 'tool_result' ? latest.get(part.call) : undefined
        if (part.kind === 'tool_result' && key !== undefined && !results.has(key))
          results.set(key, { part, message: id, cut: cutOf(t.stored.get(id), part.call) })
      }
    }
  }
  return results
}

/** Messages of the running turn: its tool calls without a result are still running. */
const liveMessages = (t: Transcript): ReadonlySet<MessageId> => {
  const turn = t.turn
  if (turn === null) return new Set()
  const ids = new Set<MessageId>(turn.tools.map(tool => tool.message))
  for (const [id, of] of t.turnOf) if (of === turn.id) ids.add(id)
  for (const run of t.runs) {
    const from = run.ids.indexOf(messageOf(turn.request))
    if (from >= 0) for (const id of run.ids.slice(from)) ids.add(id)
  }
  return ids
}

interface Context {
  readonly t: Transcript
  readonly placed: ReadonlySet<MessageId>
  readonly results: ReadonlyMap<string, StoredResult>
  readonly live: ReadonlySet<MessageId>
}

const toolsOf = (c: Context, message: MessageId, stored: Message | undefined): ToolView[] => {
  const liveTools = c.t.turn?.tools.filter(tool => tool.message === message) ?? []
  const calls = (stored?.parts ?? []).flatMap(part =>
    part.kind === 'tool_call' ? [{ call: part.call, name: part.name, arguments: part.arguments }] : [],
  )
  for (const tool of liveTools) if (!calls.some(call => call.call === tool.call)) calls.push(tool)
  return calls.map(call => {
    const key = `${message}/${call.call}`
    const held = c.results.get(key)
    const result = held?.part
    const live = liveTools.findLast(tool => tool.call === call.call)
    const status =
      result !== undefined
        ? result.is_error
          ? 'error'
          : 'done'
        : (live?.status ?? (c.live.has(message) ? 'running' : 'cancelled'))
    return {
      key,
      call: call.call,
      name: call.name,
      arguments: call.arguments,
      status,
      end: result?.end ?? live?.end ?? null,
      progress: status === 'running' ? (live?.progress ?? '') : '',
      result: result?.content ?? null,
      cut: held?.cut ? { chars: held.cut.chars, bytes: held.cut.bytes, message: held.message } : null,
      edits: result?.edits.length && status === 'done' ? result.edits : undefined,
    }
  })
}

const assistantFromMessage = (c: Context, message: Message): AssistantRow => ({
  kind: 'assistant',
  key: message.id,
  reasoning: textOf(message, 'reasoning'),
  text: textOf(message, 'text'),
  tools: toolsOf(c, message.id, message),
  state: 'stored',
  at: message.created_at,
})

const storedRow = (c: Context, id: MessageId): Row | null => {
  const message = c.t.stored.get(id)
  if (message === undefined) {
    // Placed by a reset but not read yet: what this client already drew for it, if anything.
    const extra = c.t.extras.get(id)
    if (extra !== undefined) return extraRow(c, extra.row)
    const pending = c.t.pending.get(requestOf(id))
    return pending === undefined ? null : userFromPending(pending)
  }
  // Rows the agent stored for the model only (continuations, the iteration-cap request).
  if (message.display_kind === 'hidden' && !message.widget) return null
  // The notice a turn that got no answer leaves: the failure card, as the live end draws it.
  if (message.display_kind === 'failed_turn') {
    // The stored row replaces the live end this window drew; that end's typed failure stays with it.
    const turn = c.t.turnOf.get(message.id)
    const live = turn === undefined ? undefined : c.t.extras.get(`end:${turn}`)?.row
    const end = live?.kind === 'turn-end' ? live : null
    return {
      kind: 'turn-end',
      key: message.id,
      turn: null,
      outcome: end?.outcome ?? 'failed',
      error: textOf(message, 'text'),
      failure: end?.failure ?? null,
      at: end?.at ?? message.created_at,
    }
  }
  if (message.role === 'user') return userFromMessage(message)
  if (message.role === 'assistant') return assistantFromMessage(c, message)
  return null
}

const extraRow = (c: Context, row: Extra): Row => {
  switch (row.kind) {
    case 'streaming':
    case 'unsaved': {
      // Stored but not yet placed (a page that touched no run): its stored body, in this place.
      const stored = c.t.stored.get(row.key)
      if (stored !== undefined) return assistantFromMessage(c, stored)
      return {
        kind: 'assistant',
        key: row.key,
        reasoning: row.kind === 'streaming' ? row.reasoning.text : row.reasoning,
        text: row.kind === 'streaming' ? row.text.text : row.text,
        tools: toolsOf(c, row.key, undefined),
        state: row.kind,
        at: null,
      }
    }
    case 'turn-end':
      return {
        kind: 'turn-end',
        key: row.key,
        turn: row.turn,
        outcome: row.outcome,
        error: row.error,
        failure: row.failure,
        at: row.at,
      }
    case 'notice':
      return {
        kind: 'notice',
        key: row.key,
        origin: row.origin,
        level: row.level,
        text: row.text,
        command: row.command,
      }
  }
}

/** Extras by the row they follow, in creation order. An extra whose message is placed shows there. */
export const childrenOf = (
  t: Transcript,
  placed: ReadonlySet<MessageId>,
): ReadonlyMap<RowKey | null, readonly Placed[]> => {
  const children = new Map<RowKey | null, Placed[]>()
  for (const entry of t.extras.values()) {
    if (placed.has(entry.row.key as MessageId)) continue
    const list = children.get(entry.after) ?? []
    list.push(entry)
    children.set(entry.after, list)
  }
  for (const list of children.values()) list.sort((a, b) => a.order - b.order)
  return children
}

interface Walked {
  readonly rows: readonly Row[]
  /** Every placed message (shown or not yet read) and extra, in order: the possible anchors. */
  readonly anchors: readonly RowKey[]
}

const pendingTail = (t: Transcript, placed: ReadonlySet<MessageId>): UserRow[] =>
  [...t.pending.values()]
    .filter(
      p =>
        !placed.has(messageOf(p.request)) &&
        !t.queue.some(q => q.request === p.request) &&
        t.turn?.request !== p.request,
    )
    .toSorted((a, b) => a.order - b.order)
    .map(userFromPending)

const walk = (t: Transcript): Walked => {
  const placed = placedIds(t.runs)
  const c: Context = { t, placed, results: toolResults(t), live: liveMessages(t) }
  const children = childrenOf(t, placed)
  // A turn whose end the server stored (a `failed_turn` row) shows that row; the end this window drew
  // live for it stays only as the anchor what followed it hangs on.
  const storedEnds = new Set<string>()
  for (const id of placed)
    if (t.stored.get(id)?.display_kind === 'failed_turn') {
      const turn = t.turnOf.get(id)
      if (turn !== undefined) storedEnds.add(turn)
    }
  const rows: Row[] = []
  const anchors: RowKey[] = []
  const visit = (key: RowKey | null): void => {
    for (const entry of children.get(key) ?? []) {
      if (entry.row.kind !== 'turn-end' || !storedEnds.has(entry.row.turn)) rows.push(extraRow(c, entry.row))
      anchors.push(entry.row.key)
      visit(entry.row.key)
    }
  }
  if (t.runs[0]?.start === true) visit(null)
  t.runs.forEach((run, r) => {
    const first = run.ids[0]
    if (r > 0 && first !== undefined) rows.push({ kind: 'gap', key: `gap:${first}`, before: first })
    for (const id of run.ids) {
      const row = storedRow(c, id)
      if (row !== null) rows.push(row)
      anchors.push(id)
      visit(id)
    }
  })
  rows.push(...pendingTail(t, placed))
  return { rows, anchors }
}

/** The thread in display order: user and assistant messages, turn ends, notices, gaps. */
export const thread = (t: Transcript): readonly Row[] => walk(t).rows

/** Placed messages (read or not) and extras in display order: the rows others can follow. */
export const anchors = (t: Transcript): readonly RowKey[] => walk(t).anchors

/** Open questions as cards: the backend's open set, never one already settled (T12). */
export const prompts = (t: Transcript): readonly Prompt[] => t.prompts

export const status = (t: Transcript): Status => ({
  running: t.turn !== null,
  turn: t.turn?.id ?? null,
  request: t.turn?.request ?? null,
  phase: t.turn?.phase ?? null,
  stopping: t.turn?.stopping ?? false,
  startedAt: t.turn?.startedAt ?? null,
})

export const queue = (t: Transcript): readonly QueuedInput[] => t.queue

/** The queue waits for the person (a Stop held it): Resume or new input runs it. */
export const queueHeld = (t: Transcript): boolean => t.held && t.queue.length > 0

export const paging = (t: Transcript): Paging => ({
  older: t.runs[0]?.start !== true,
  next: nextPage(t.runs, id => t.stored.has(id)),
})

export const header = (t: Transcript): Session | null => t.header

/**
 * The prompt this client drew at Enter that the server has not started or stored yet: the
 * window shows it working (Stop, the loading line) from Enter on, as main does. Not busy: busy
 * stays the server's run state (`status`).
 */
export const sending = (t: Transcript): RequestId | null => {
  for (const prompt of [...t.pending.values()].toSorted((a, b) => b.order - a.order)) {
    if (t.stored.has(messageOf(prompt.request))) continue
    if (t.queue.some(q => q.request === prompt.request)) continue
    return prompt.request
  }
  return null
}

/** The run state as the window shows it: the server's, or a prompt sent and not started yet. */
/** The turn a Stop names: the running one, or, before its `turn.started` arrives, the one the
 * newest admitted prompt's receipt said it started (unless that turn has already ended). */
export const stopTarget = (t: Transcript): TurnId | undefined => {
  if (t.turn !== null) return t.turn.id
  const started = [...t.pending.values()].filter(p => p.turn !== undefined && !t.ended.has(p.turn))
  return started.at(-1)?.turn
}

export const shownStatus = (t: Transcript): Status => {
  const current = status(t)
  if (current.running) return current
  const request = sending(t)
  return request === null ? current : { ...current, running: true, request }
}
