/**
 * The transcript domain. One store per session holds every message keyed by the identity
 * the wire carries; no message is ever matched by its text (T1-T4).
 *
 * Identity:
 * - a user prompt is `sub:<submissionId>` from Enter to its stored row;
 * - an assistant turn is `turn:<turnId>` from its first delta to its committed rows;
 * - a stored row with neither id (history written before ids existed) is `row:<rowId>`;
 * - a client-only notice is `local:<id>`, placed after the message it is anchored to.
 */

import type { RequestId, RowId, Seq, SubmissionId, ToolCallId, TurnId } from '../core/ids'

export type JsonValue =
  | null
  | boolean
  | number
  | string
  | readonly JsonValue[]
  | { readonly [key: string]: JsonValue }

export interface Attachment {
  readonly id: string
  readonly kind: 'image' | 'file' | 'url'
  readonly name: string
  readonly mime: string | null
  /** Where the renderer can load it from (a backend media URL); null while uploading. */
  readonly href: string | null
}

export type ToolStatus = 'running' | 'done' | 'failed'

export type Part =
  | { readonly kind: 'text'; readonly text: string }
  | { readonly kind: 'reasoning'; readonly text: string }
  | {
      readonly kind: 'tool'
      readonly callId: ToolCallId
      readonly name: string
      readonly args: JsonValue
      readonly status: ToolStatus
      readonly progress: string | null
      readonly result: JsonValue | null
    }
  | { readonly kind: 'attachment'; readonly attachment: Attachment }

export type Role = 'user' | 'assistant' | 'tool' | 'system'

/** A row as the backend stores it. `turnId`/`submissionId` are null only on old history. */
export interface StoredRow {
  readonly rowId: RowId
  readonly role: Role
  readonly turnId: TurnId | null
  readonly submissionId: SubmissionId | null
  readonly parts: readonly Part[]
  /** For a `tool` row: the call it answers. */
  readonly answers: ToolCallId | null
  readonly createdAt: number
}

export type MessageKey = `sub:${string}` | `turn:${string}` | `row:${number}` | `local:${string}`

export type PromptState = 'pending' | 'accepted' | 'committed'

export interface PromptMessage {
  readonly kind: 'prompt'
  readonly key: MessageKey
  readonly text: string
  readonly attachments: readonly Attachment[]
  readonly state: PromptState
  /** The first row id once stored; null while only local or live. */
  readonly rowId: RowId | null
  /** Arrival order among messages without a row id. */
  readonly arrival: number
  readonly createdAt: number
}

/** Text written at offsets: `text` is the contiguous prefix; later chunks wait in `ahead`. */
export interface LiveText {
  readonly text: string
  readonly ahead: ReadonlyMap<number, string>
}

export type LivePart =
  | { readonly kind: 'text' | 'reasoning'; readonly body: LiveText }
  | Extract<Part, { kind: 'tool' }>

export type TurnPhase = 'live' | 'stored' | 'committed'

export interface TurnMessage {
  readonly kind: 'turn'
  readonly key: MessageKey
  readonly turnId: TurnId | null
  readonly submissionId: SubmissionId | null
  /** live: assembled from deltas; stored: from history rows only; committed: final. */
  readonly phase: TurnPhase
  readonly live: ReadonlyMap<number, LivePart>
  /** Stored rows of this turn keyed by row id (a turn spans several rows). */
  readonly rows: ReadonlyMap<number, StoredRow>
  readonly rowId: RowId | null
  readonly arrival: number
  readonly createdAt: number
}

export interface NoticeMessage {
  readonly kind: 'notice'
  readonly key: MessageKey
  readonly tone: 'info' | 'error'
  readonly text: string
  readonly anchor: MessageKey | null
  readonly arrival: number
}

export type Message = PromptMessage | TurnMessage | NoticeMessage

export type RequestKind = 'approval' | 'clarify' | 'secret'

export interface OpenRequest {
  readonly requestId: RequestId
  readonly kind: RequestKind
  readonly turnId: TurnId | null
  readonly payload: JsonValue
}

export type RequestOutcome = 'answered' | 'withdrawn' | 'expired'

export interface RunStatus {
  readonly running: boolean
  readonly turnId: TurnId | null
}

/** Events of one session's stream. Every frame carries a seq; the store applies them in seq order. */
export type StreamEvent =
  | {
      readonly type: 'prompt.accepted'
      readonly submissionId: SubmissionId
      readonly text: string
      readonly attachments: readonly Attachment[]
      readonly at: number
    }
  | {
      readonly type: 'turn.started'
      readonly turnId: TurnId
      readonly submissionId: SubmissionId | null
      readonly at: number
    }
  | {
      readonly type: 'part.text'
      readonly turnId: TurnId
      readonly index: number
      readonly channel: 'text' | 'reasoning'
      readonly offset: number
      readonly text: string
    }
  | {
      readonly type: 'tool.started'
      readonly turnId: TurnId
      readonly index: number
      readonly callId: ToolCallId
      readonly name: string
      readonly args: JsonValue
    }
  | { readonly type: 'tool.progress'; readonly turnId: TurnId; readonly index: number; readonly text: string }
  | {
      readonly type: 'tool.finished'
      readonly turnId: TurnId
      readonly index: number
      readonly status: 'done' | 'failed'
      readonly result: JsonValue
    }
  /** The turn's final rows. After it, live deltas for the turn are ignored. */
  | { readonly type: 'turn.committed'; readonly turnId: TurnId; readonly rows: readonly StoredRow[] }
  | { readonly type: 'rows.appended'; readonly rows: readonly StoredRow[] }
  /** History was rewritten (rewind, branch, edit): drop stored messages and reload. */
  | { readonly type: 'history.reset'; readonly epoch: number }
  | { readonly type: 'status'; readonly status: RunStatus }
  | { readonly type: 'request.opened'; readonly request: OpenRequest }
  | { readonly type: 'request.closed'; readonly requestId: RequestId; readonly outcome: RequestOutcome }

export interface Frame {
  readonly seq: Seq
  readonly event: StreamEvent
}

/** What the backend returns when a session is opened or resynced: the state as of `cursor`. */
export interface Snapshot {
  readonly cursor: Seq | 0
  readonly epoch: number
  /** The newest rows; authoritative for every row id at or above `tailFrom`. */
  readonly tail: readonly StoredRow[]
  readonly tailFrom: RowId
  /** True when rows exist below `tailFrom`. */
  readonly hasOlder: boolean
  readonly live: LiveTurnSnapshot | null
  readonly requests: readonly OpenRequest[]
  readonly status: RunStatus
}

export interface LiveTurnSnapshot {
  readonly turnId: TurnId
  readonly submissionId: SubmissionId | null
  readonly parts: readonly { readonly index: number; readonly part: Part }[]
  readonly at: number
}

/** An older page read by cursor. Rows are immutable once stored, so a page only adds. */
export interface Page {
  readonly epoch: number
  /** The cursor it was read with: the oldest row held when it was asked for. */
  readonly before: RowId
  readonly rows: readonly StoredRow[]
  readonly hasOlder: boolean
}

export interface RequestEntry {
  readonly request: OpenRequest
  readonly state: 'open' | 'answering' | RequestOutcome
}

export interface Transcript {
  readonly epoch: number
  /** Highest seq applied; every frame at or below it has been applied exactly once. */
  readonly applied: Seq | 0
  /** Frames that arrived ahead of a gap, waiting for the missing seqs. */
  readonly ahead: ReadonlyMap<number, StreamEvent>
  readonly messages: ReadonlyMap<MessageKey, Message>
  readonly requests: ReadonlyMap<RequestId, RequestEntry>
  readonly status: RunStatus
  readonly hasOlder: boolean
  /** True until the first snapshot is applied. */
  readonly loading: boolean
  readonly nextArrival: number
}
