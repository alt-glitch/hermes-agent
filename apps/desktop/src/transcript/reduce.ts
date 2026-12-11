/**
 * The pure transcript reducer. Every input is idempotent by construction:
 * - frames apply in seq order through a reorder buffer, each seq once (duplicates, replays
 *   from a cursor and reordering collapse to the clean sequence);
 * - stored rows are immutable within an epoch, so merging a page is a keyed union;
 * - live text is written at its wire offset, so overlap with a snapshot is harmless (T2);
 * - a snapshot older than what is applied is ignored, so a late reply cannot rewind (T7).
 */

import type { RequestId, Seq, SubmissionId, TurnId } from '../core/ids'
import type {
  Attachment,
  Frame,
  LivePart,
  LiveText,
  Message,
  MessageKey,
  NoticeMessage,
  Page,
  Part,
  PromptMessage,
  RequestEntry,
  Snapshot,
  StoredRow,
  StreamEvent,
  Transcript,
  TurnMessage,
} from './types'

export const emptyTranscript = (): Transcript => ({
  epoch: 0,
  applied: 0,
  ahead: new Map(),
  messages: new Map(),
  requests: new Map(),
  status: { running: false, turnId: null },
  hasOlder: false,
  loading: true,
  nextArrival: 0,
})

export const promptKey = (id: SubmissionId): MessageKey => `sub:${id}`
export const turnKey = (id: TurnId): MessageKey => `turn:${id}`

const rowKey = (row: StoredRow): MessageKey => {
  if (row.role === 'user') return row.submissionId === null ? `row:${row.rowId}` : promptKey(row.submissionId)
  return row.turnId === null ? `row:${row.rowId}` : turnKey(row.turnId)
}

/** Write `chunk` at `offset`. Text already covered is skipped; text past a gap waits. */
export const writeAt = (body: LiveText, offset: number, chunk: string): LiveText => {
  if (chunk.length === 0) return body
  if (offset > body.text.length) {
    if (body.ahead.get(offset) === chunk) return body
    const ahead = new Map(body.ahead)
    ahead.set(offset, chunk)
    return { text: body.text, ahead }
  }
  const end = offset + chunk.length
  if (end <= body.text.length) return body
  let text = body.text + chunk.slice(body.text.length - offset)
  if (body.ahead.size === 0) return { text, ahead: body.ahead }
  const ahead = new Map(body.ahead)
  for (let moved = true; moved;) {
    moved = false
    for (const [at, waiting] of ahead) {
      if (at > text.length) continue
      ahead.delete(at)
      if (at + waiting.length > text.length) text += waiting.slice(text.length - at)
      moved = true
    }
  }
  return { text, ahead }
}

const emptyText: LiveText = { text: '', ahead: new Map() }

const withMessage = (t: Transcript, message: Message): Transcript => {
  const messages = new Map(t.messages)
  messages.set(message.key, message)
  return { ...t, messages }
}

const minRow = <T extends number | null>(a: T, b: T): T => (a === null ? b : b === null ? a : a < b ? a : b)

const newTurn = (
  t: Transcript,
  key: MessageKey,
  turnId: TurnId | null,
  submissionId: SubmissionId | null,
  at: number,
): TurnMessage => ({
  kind: 'turn',
  key,
  turnId,
  submissionId,
  phase: 'stored',
  live: new Map(),
  rows: new Map(),
  rowId: null,
  arrival: t.nextArrival,
  createdAt: at,
})

const promptFromRow = (row: StoredRow): { text: string; attachments: Attachment[] } => {
  const text: string[] = []
  const attachments: Attachment[] = []
  for (const part of row.parts) {
    if (part.kind === 'text') text.push(part.text)
    if (part.kind === 'attachment') attachments.push(part.attachment)
  }
  return { text: text.join(''), attachments }
}

const mergeRow = (t: Transcript, row: StoredRow): Transcript => {
  const key = rowKey(row)
  const existing = t.messages.get(key)
  const bump = existing === undefined ? { ...t, nextArrival: t.nextArrival + 1 } : t
  if (row.role === 'user') {
    const { text, attachments } = promptFromRow(row)
    const base = existing?.kind === 'prompt' ? existing : undefined
    const prompt: PromptMessage = {
      kind: 'prompt',
      key,
      text,
      attachments,
      state: 'committed',
      rowId: minRow(base?.rowId ?? null, row.rowId),
      arrival: base?.arrival ?? t.nextArrival,
      createdAt: base?.createdAt ?? row.createdAt,
    }
    return withMessage(bump, prompt)
  }
  const base = existing?.kind === 'turn' ? existing : newTurn(t, key, row.turnId, null, row.createdAt)
  if (base.rows.has(row.rowId)) return t
  const rows = new Map(base.rows)
  rows.set(row.rowId, row)
  const turn: TurnMessage = { ...base, rows, rowId: minRow(base.rowId, row.rowId) }
  return withMessage(bump, turn)
}

const mergeRows = (t: Transcript, rows: readonly StoredRow[]): Transcript => rows.reduce(mergeRow, t)

const touchTurn = (
  t: Transcript,
  turnId: TurnId,
  at: number,
  edit: (turn: TurnMessage) => TurnMessage,
): Transcript => {
  const key = turnKey(turnId)
  const existing = t.messages.get(key)
  if (existing !== undefined && existing.kind !== 'turn') return t
  if (existing?.phase === 'committed') return t
  const base = existing ?? newTurn(t, key, turnId, null, at)
  const next = edit(base.phase === 'stored' ? { ...base, phase: 'live' } : base)
  const bumped = existing === undefined ? { ...t, nextArrival: t.nextArrival + 1 } : t
  return withMessage(bumped, next)
}

const editLive = (
  turn: TurnMessage,
  index: number,
  edit: (part: LivePart | undefined) => LivePart | undefined,
): TurnMessage => {
  const before = turn.live.get(index)
  const after = edit(before)
  if (after === before || after === undefined) return turn
  const live = new Map(turn.live)
  live.set(index, after)
  return { ...turn, live }
}

const applyEvent = (t: Transcript, event: StreamEvent): Transcript => {
  switch (event.type) {
    case 'prompt.accepted': {
      const key = promptKey(event.submissionId)
      const existing = t.messages.get(key)
      if (existing?.kind === 'prompt') {
        return existing.state === 'pending' ? withMessage(t, { ...existing, state: 'accepted' }) : t
      }
      const prompt: PromptMessage = {
        kind: 'prompt',
        key,
        text: event.text,
        attachments: event.attachments,
        state: 'accepted',
        rowId: null,
        arrival: t.nextArrival,
        createdAt: event.at,
      }
      return withMessage({ ...t, nextArrival: t.nextArrival + 1 }, prompt)
    }
    case 'turn.started':
      return touchTurn(t, event.turnId, event.at, turn => ({
        ...turn,
        submissionId: turn.submissionId ?? event.submissionId,
      }))
    case 'part.text':
      return touchTurn(t, event.turnId, 0, turn =>
        editLive(turn, event.index, part => {
          const body = part !== undefined && part.kind === event.channel ? part.body : emptyText
          const next = writeAt(body, event.offset, event.text)
          return next === body && part !== undefined ? part : { kind: event.channel, body: next }
        }),
      )
    case 'tool.started':
      return touchTurn(t, event.turnId, 0, turn =>
        editLive(turn, event.index, part =>
          part?.kind === 'tool'
            ? part
            : {
                kind: 'tool',
                callId: event.callId,
                name: event.name,
                args: event.args,
                status: 'running',
                progress: null,
                result: null,
              },
        ),
      )
    case 'tool.progress':
      return touchTurn(t, event.turnId, 0, turn =>
        editLive(turn, event.index, part =>
          part?.kind === 'tool' && part.status === 'running' ? { ...part, progress: event.text } : part,
        ),
      )
    case 'tool.finished':
      return touchTurn(t, event.turnId, 0, turn =>
        editLive(turn, event.index, part =>
          part?.kind === 'tool' ? { ...part, status: event.status, result: event.result } : part,
        ),
      )
    case 'turn.committed': {
      const merged = mergeRows(t, event.rows)
      const key = turnKey(event.turnId)
      const turn = merged.messages.get(key)
      if (turn === undefined || turn.kind !== 'turn') return merged
      return withMessage(merged, { ...turn, phase: 'committed', live: new Map() })
    }
    case 'rows.appended':
      return mergeRows(t, event.rows)
    case 'history.reset':
      return event.epoch === t.epoch ? t : dropHistory(t, event.epoch)
    case 'status':
      return { ...t, status: event.status }
    case 'request.opened': {
      if (t.requests.has(event.request.requestId)) return t
      const requests = new Map(t.requests)
      requests.set(event.request.requestId, { request: event.request, state: 'open' })
      return { ...t, requests }
    }
    case 'request.closed':
      return closeRequest(t, event.requestId, event.outcome)
  }
}

const closeRequest = (t: Transcript, id: RequestId, outcome: RequestEntry['state']): Transcript => {
  const entry = t.requests.get(id)
  if (entry === undefined || entry.state === outcome) return t
  if (entry.state !== 'open' && entry.state !== 'answering') return t
  const requests = new Map(t.requests)
  requests.set(id, { ...entry, state: outcome })
  return { ...t, requests }
}

/** A new epoch: stored history is gone. Local prompts not yet stored and notices stay. */
const dropHistory = (t: Transcript, epoch: number): Transcript => ({ ...dropStored(t), epoch })

/**
 * Forget stored rows. Messages that exist only locally or live keep their identity, so the
 * screen does not lose a prompt the user just typed or a reply that is still streaming.
 */
const dropStored = (t: Transcript): Transcript => {
  const messages = new Map<MessageKey, Message>()
  for (const [key, message] of t.messages) {
    if (message.kind === 'notice') messages.set(key, message)
    if (message.kind === 'prompt' && message.rowId === null) messages.set(key, message)
    if (message.kind === 'turn' && message.phase === 'live')
      messages.set(key, { ...message, rows: new Map(), rowId: null })
  }
  return { ...t, messages }
}

const holdsRow = (t: Transcript, row: StoredRow): boolean => {
  const message = t.messages.get(rowKey(row))
  if (message?.kind === 'prompt') return message.rowId === row.rowId
  return message?.kind === 'turn' && message.rows.has(row.rowId)
}

const holdsStored = (t: Transcript): boolean => oldestRow(t) !== null

/** Apply the frames waiting right after `applied`, in seq order, until the next gap. */
const drain = (t: Transcript): Transcript => {
  const next = t.applied + 1
  const event = t.ahead.get(next)
  if (event === undefined) return t
  const ahead = new Map(t.ahead)
  ahead.delete(next)
  return drain({ ...applyEvent({ ...t, ahead }, event), applied: next as Seq })
}

/** Apply one frame. Frames at or below `applied` are already in; frames past a gap wait. */
export const applyFrame = (t: Transcript, frame: Frame): Transcript => {
  if (frame.seq <= t.applied || t.ahead.has(frame.seq)) return t
  const ahead = new Map(t.ahead)
  ahead.set(frame.seq, frame.event)
  return t.loading ? { ...t, ahead } : drain({ ...t, ahead })
}

/** True when frames are waiting behind a missing seq: the caller should replay from `applied`. */
export const hasGap = (t: Transcript): boolean => !t.loading && t.ahead.size > 0

const livePartFrom = (part: Part): LivePart | undefined => {
  if (part.kind === 'text' || part.kind === 'reasoning')
    return { kind: part.kind, body: { text: part.text, ahead: new Map() } }
  if (part.kind === 'tool') return part
  return undefined
}

export const applySnapshot = (t: Transcript, snap: Snapshot): Transcript => {
  const stale = snap.epoch < t.epoch || (snap.epoch === t.epoch && snap.cursor < t.applied)
  if (!t.loading && stale) return t
  // The tail continues what is held only if it overlaps it or reaches the first row;
  // otherwise rows are missing in between, so the held rows are let go and re-read.
  const continues = snap.epoch === t.epoch && (!snap.hasOlder || snap.tail.some(row => holdsRow(t, row)))
  const restart = t.loading || !holdsStored(t) || !continues
  let next: Transcript = snap.epoch !== t.epoch ? dropHistory(t, snap.epoch) : restart ? dropStored(t) : t
  next = mergeRows(next, snap.tail)
  next = settleOtherTurns(next, snap.live?.turnId ?? null)
  if (snap.live !== null) {
    const live = snap.live
    next = touchTurn(next, live.turnId, live.at, turn => {
      let edited: TurnMessage = { ...turn, submissionId: turn.submissionId ?? live.submissionId }
      for (const { index, part } of live.parts) {
        const incoming = livePartFrom(part)
        if (incoming === undefined) continue
        edited = editLive(edited, index, existing => {
          if (existing === undefined || incoming.kind === 'tool') return incoming
          if (existing.kind !== incoming.kind) return incoming
          return { kind: existing.kind, body: writeAt(existing.body, 0, incoming.body.text) }
        })
      }
      return edited
    })
  }
  const requests = new Map<RequestId, RequestEntry>()
  for (const [id, entry] of next.requests) {
    const stillOpen = snap.requests.some(r => r.requestId === id)
    const settled = entry.state !== 'open' && entry.state !== 'answering'
    requests.set(id, stillOpen || settled ? entry : { ...entry, state: 'withdrawn' })
  }
  for (const request of snap.requests) {
    if (!requests.has(request.requestId)) requests.set(request.requestId, { request, state: 'open' })
  }
  const ahead = new Map<number, StreamEvent>()
  for (const [at, event] of next.ahead) if (at > snap.cursor) ahead.set(at, event)
  const hasOlder = restart ? snap.hasOlder : next.hasOlder
  return drain({
    ...next,
    requests,
    ahead,
    status: snap.status,
    applied: snap.cursor,
    loading: false,
    hasOlder,
  })
}

/** As of a snapshot only its live turn streams; any other turn held as live has finished. */
const settleOtherTurns = (t: Transcript, liveTurn: TurnId | null): Transcript => {
  let messages: Map<MessageKey, Message> | null = null
  for (const [key, message] of t.messages) {
    if (message.kind !== 'turn' || message.phase !== 'live' || message.turnId === liveTurn) continue
    messages ??= new Map(t.messages)
    messages.set(key, { ...message, phase: 'committed', live: new Map() })
  }
  return messages === null ? t : { ...t, messages }
}

/** Merge an older page. A page read with another cursor or epoch no longer fits and is dropped. */
export const applyPage = (t: Transcript, page: Page): Transcript => {
  if (page.epoch !== t.epoch || page.before !== oldestRow(t)) return t
  return { ...mergeRows(t, page.rows), hasOlder: page.hasOlder }
}

/** The oldest stored row held, the cursor for reading the next older page. */
export const oldestRow = (t: Transcript): number | null => {
  let oldest: number | null = null
  for (const message of t.messages.values()) {
    if (message.kind === 'notice' || message.rowId === null) continue
    if (oldest === null || message.rowId < oldest) oldest = message.rowId
  }
  return oldest
}

/** The composer's optimistic prompt, shown at Enter. Idempotent per submission id. */
export const submitLocal = (
  t: Transcript,
  prompt: { submissionId: SubmissionId; text: string; attachments: readonly Attachment[]; at: number },
): Transcript => {
  const key = promptKey(prompt.submissionId)
  if (t.messages.has(key)) return t
  const message: PromptMessage = {
    kind: 'prompt',
    key,
    text: prompt.text,
    attachments: prompt.attachments,
    state: 'pending',
    rowId: null,
    arrival: t.nextArrival,
    createdAt: prompt.at,
  }
  return withMessage({ ...t, nextArrival: t.nextArrival + 1 }, message)
}

/** The backend refused the prompt before admitting it: the optimistic row goes; the caller restores the draft. */
export const refuseLocal = (t: Transcript, id: SubmissionId): Transcript => {
  const key = promptKey(id)
  const existing = t.messages.get(key)
  if (existing?.kind !== 'prompt' || existing.state !== 'pending') return t
  const messages = new Map(t.messages)
  messages.delete(key)
  return { ...t, messages }
}

export const addNotice = (
  t: Transcript,
  notice: { id: string; tone: NoticeMessage['tone']; text: string; anchor: MessageKey | null },
): Transcript => {
  const key: MessageKey = `local:${notice.id}`
  if (t.messages.has(key)) return t
  const message: NoticeMessage = {
    kind: 'notice',
    key,
    tone: notice.tone,
    text: notice.text,
    anchor: notice.anchor,
    arrival: t.nextArrival,
  }
  return withMessage({ ...t, nextArrival: t.nextArrival + 1 }, message)
}

export const dismissNotice = (t: Transcript, key: MessageKey): Transcript => {
  if (t.messages.get(key)?.kind !== 'notice') return t
  const messages = new Map(t.messages)
  messages.delete(key)
  return { ...t, messages }
}

/** The user answered a request: the card shows progress until the backend closes it. */
export const answerLocal = (t: Transcript, id: RequestId): Transcript => {
  const entry = t.requests.get(id)
  if (entry?.state !== 'open') return t
  const requests = new Map(t.requests)
  requests.set(id, { ...entry, state: 'answering' })
  return { ...t, requests }
}

/** The answer failed to send: the card is offered again. */
export const answerFailed = (t: Transcript, id: RequestId): Transcript => {
  const entry = t.requests.get(id)
  if (entry?.state !== 'answering') return t
  const requests = new Map(t.requests)
  requests.set(id, { ...entry, state: 'open' })
  return { ...t, requests }
}
