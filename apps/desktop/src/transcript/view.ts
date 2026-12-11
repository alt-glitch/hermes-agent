/**
 * Views derived from a transcript. Nothing here is stored: the transcript is the one copy,
 * and every list the UI draws (the thread, the sidebar preview, the open cards) is a
 * function of it.
 */

import type {
  JsonValue,
  MessageKey,
  Message,
  Part,
  RequestEntry,
  StoredRow,
  Transcript,
  TurnMessage,
} from './types'

export type ViewMessage =
  | {
      readonly kind: 'prompt'
      readonly key: MessageKey
      readonly text: string
      readonly attachments: Extract<Part, { kind: 'attachment' }>['attachment'][]
      readonly pending: boolean
    }
  | {
      readonly kind: 'turn'
      readonly key: MessageKey
      readonly parts: readonly Part[]
      readonly streaming: boolean
    }
  | {
      readonly kind: 'notice'
      readonly key: MessageKey
      readonly tone: 'info' | 'error'
      readonly text: string
    }

/** The parts of a turn: live parts while it streams, else its stored rows in row order. */
export const turnParts = (turn: TurnMessage): Part[] => {
  if (turn.phase === 'live') {
    return [...turn.live.entries()]
      .toSorted(([a], [b]) => a - b)
      .map(([, part]) => (part.kind === 'tool' ? part : { kind: part.kind, text: part.body.text }))
      .filter(part => part.kind === 'tool' || part.text.length > 0)
  }
  return partsFromRows([...turn.rows.values()])
}

/** Rows to parts. A tool row answers the latest unanswered call with its id within the turn. */
export const partsFromRows = (rows: readonly StoredRow[]): Part[] => {
  const parts: Part[] = []
  for (const row of rows.toSorted((a, b) => a.rowId - b.rowId)) {
    if (row.role !== 'tool') {
      parts.push(...row.parts)
      continue
    }
    let answered = false
    for (let i = parts.length - 1; i >= 0 && !answered; i--) {
      const part = parts[i]
      if (part?.kind !== 'tool' || part.callId !== row.answers || part.result !== null) continue
      parts[i] = { ...part, status: 'done', result: resultOf(row) }
      answered = true
    }
  }
  return parts
}

const resultOf = (row: StoredRow): JsonValue => {
  const texts = row.parts.flatMap(part => (part.kind === 'text' ? [part.text] : []))
  return texts.join('')
}

const sortKey = (message: Message): readonly [number, number] =>
  message.kind === 'notice' ? [Infinity, message.arrival] : [message.rowId ?? Infinity, message.arrival]

/** The thread in display order: stored rows by row id, then live and local ones by arrival. */
export const orderedMessages = (t: Transcript): Message[] => {
  const notices = new Map<MessageKey, Message[]>()
  const loose: Message[] = []
  const main: Message[] = []
  for (const message of t.messages.values()) {
    if (message.kind !== 'notice') {
      main.push(message)
      continue
    }
    if (message.anchor === null) {
      loose.push(message)
      continue
    }
    if (!t.messages.has(message.anchor)) continue
    notices.set(message.anchor, [...(notices.get(message.anchor) ?? []), message])
  }
  const all = [...main, ...loose].toSorted((a, b) => {
    const [ra, aa] = sortKey(a)
    const [rb, ab] = sortKey(b)
    return ra === rb ? aa - ab : ra - rb
  })
  const out: Message[] = []
  for (const message of all) {
    out.push(message)
    const attached = notices.get(message.key)
    if (attached !== undefined) out.push(...attached.toSorted((a, b) => sortKey(a)[1] - sortKey(b)[1]))
  }
  return out
}

/** The thread as drawn. A finished turn that produced nothing draws nothing. */
export const viewMessages = (t: Transcript): ViewMessage[] =>
  orderedMessages(t).flatMap((message): ViewMessage[] => {
    switch (message.kind) {
      case 'prompt':
        return [
          {
            kind: 'prompt',
            key: message.key,
            text: message.text,
            attachments: [...message.attachments],
            pending: message.state === 'pending',
          },
        ]
      case 'turn': {
        const parts = turnParts(message)
        const streaming = message.phase === 'live'
        return parts.length === 0 && !streaming ? [] : [{ kind: 'turn', key: message.key, parts, streaming }]
      }
      case 'notice':
        return [{ kind: 'notice', key: message.key, tone: message.tone, text: message.text }]
    }
  })

/** Cards to show: one per open request, never one that was answered or withdrawn (T12). */
export const openRequests = (t: Transcript): RequestEntry[] =>
  [...t.requests.values()].filter(entry => entry.state === 'open' || entry.state === 'answering')

/** Busy is the backend's run status, nothing else (T8). */
export const isBusy = (t: Transcript): boolean => t.status.running
