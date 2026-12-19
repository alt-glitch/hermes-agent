/**
 * The transcript of one session: what the wire told this client, held so that every view the UI
 * draws is a pure function of it.
 *
 * Identity is carried, never rebuilt from content (T1-T4):
 * - a user message's key is the request id the client minted at Enter; `turn.started` and the
 *   stored row carry the same id, so the row drawn at Enter, the live row and the reloaded row
 *   are one row;
 * - an assistant message's key is the id `message.started` announced; it is its stored id;
 * - a tool call is `<message>/<call>` (providers reuse call ids across replies);
 * - rows only this client knows (a reply the server never stored, a turn's failure, a notice) are
 *   keyed by their own id and placed after the row they followed when they appeared.
 *
 * Order: stored messages sit in `runs`, each a gapless stretch of the server's stored order,
 * oldest run first. A page joins the runs it overlaps or adjoins; a stretch that touches no run is
 * kept as content only, because nothing says where it goes (T4).
 */

import type {
  Attachment,
  AttachmentId,
  FileEdit,
  LiveTool,
  Message,
  MessageId,
  Notice,
  Prompt,
  PromptId,
  QueuedInput,
  RequestId,
  Session,
  SessionId,
  ToolCallId,
  TurnId,
  TurnError,
  TurnOutcome,
  TurnPhase,
} from '@hermes/wire'

/** A row's key in the thread: a message id, or a client row's own key. */
export type RowKey = string

/** A gapless stretch of stored messages, oldest first. `start`: it begins the session. */
export interface Run {
  readonly ids: readonly MessageId[]
  readonly start: boolean
  /**
   * The reset generation (`Transcript.generation`) that last confirmed the end of this run.
   * A rewind is announced on the stream; a reset that skipped frames may have skipped one, so a
   * stretch read after that reset outranks a run learned before it.
   */
  readonly seen: number
}

/** Streamed text. `length` counts code points, the unit of the wire's delta offsets. */
export interface Body {
  readonly text: string
  readonly length: number
}

/** A reply the model is still writing (announced by `message.started`, not yet stored). */
export interface StreamingReply {
  readonly kind: 'streaming'
  readonly key: MessageId
  readonly turn: TurnId
  readonly text: Body
  readonly reasoning: Body
}

/** A reply whose turn ended before it was stored (interrupted, failed): kept as it was drawn. */
export interface UnsavedReply {
  readonly kind: 'unsaved'
  readonly key: MessageId
  readonly text: string
  readonly reasoning: string
}

/** How a turn ended, when the user must be told: failure text, or the interrupted marker. */
export interface TurnEnd {
  readonly kind: 'turn-end'
  readonly key: RowKey
  readonly turn: TurnId
  readonly outcome: TurnOutcome
  readonly error: string | null
  /** Why a failed turn failed, as the server classified it. */
  readonly failure: TurnError | null
  /** When this window learned the turn ended (epoch seconds); null until the session stamps it. */
  readonly at: number | null
}

export type NoticeLevel = Notice['level']

/** A line from the server (`notice`) or from this client (a refused send, a lost connection). */
export interface NoticeEntry {
  readonly kind: 'notice'
  readonly key: RowKey
  readonly origin: 'server' | 'client'
  readonly level: NoticeLevel
  readonly text: string
  /** A slash command's output: the command as typed (`/help`); null for any other notice. */
  readonly command: string | null
}

/** A row the stored transcript does not hold (yet), placed after the row it followed. */
export type Extra = StreamingReply | UnsavedReply | TurnEnd | NoticeEntry

export interface Placed {
  readonly row: Extra
  /** The row it follows; null: the start of the session. */
  readonly after: RowKey | null
  /** Creation order: rows after the same anchor show in the order they appeared. */
  readonly order: number
}

/** A prompt drawn at Enter, under the request id its `turn.send` carries. */
export interface PendingPrompt {
  readonly request: RequestId
  readonly widget?: string
  readonly text: string
  readonly attachments: readonly Attachment[]
  readonly order: number
  /** When the user pressed Enter (seconds since the epoch), if the caller said. */
  readonly at: number | null
  /** The server's receipt came back: it holds the prompt (stored, queued or running) from then on. */
  readonly admitted: boolean
  /** The turn the receipt said this prompt started, before `turn.started` reaches the stream. */
  readonly turn?: TurnId
}

/** The running turn as the server's live state holds it. */
export interface LiveTurnMirror {
  readonly id: TurnId
  readonly request: RequestId
  readonly startedAt: number
  readonly phase: TurnPhase
  readonly stopping: boolean
  readonly tools: readonly LiveTool[]
}

export interface Transcript {
  readonly session: SessionId
  /** Stored messages by id, from `turn.started`, `message.committed` and pages. Immutable rows. */
  readonly stored: ReadonlyMap<MessageId, Message>
  /** The turn that wrote a message, where the wire said so. */
  readonly turnOf: ReadonlyMap<MessageId, TurnId>
  readonly runs: readonly Run[]
  /** The newest row the live stream placed: the anchor for the next row it creates. */
  readonly tip: RowKey | null
  readonly extras: ReadonlyMap<RowKey, Placed>
  readonly pending: ReadonlyMap<RequestId, PendingPrompt>
  readonly turn: LiveTurnMirror | null
  readonly queue: readonly QueuedInput[]
  /** A person's Stop holds the queue: nothing in it starts until new input or `turn.resume`. */
  readonly held: boolean
  readonly prompts: readonly Prompt[]
  /** Prompts known to be settled: a replayed `prompt.opened` never brings one back (T12). */
  readonly closed: ReadonlySet<PromptId>
  /** Turns known to be over: a replayed `turn.started` never restarts one (T8). */
  readonly ended: ReadonlySet<TurnId>
  readonly header: Session | null
  readonly nextOrder: number
  /**
   * Stored messages a rewind took back, and the client rows that left with them: a page or a
   * replay read before the rewind never brings one back (T3).
   */
  readonly removed: ReadonlySet<RowKey>
  /** How many resets this transcript applied: a page records it when it is read. */
  readonly generation: number
}

export interface AttachmentView {
  readonly id: AttachmentId
  readonly name: string
  readonly mime: string
}

/** `cancelled`: the call's turn ended before it returned a result. */
export type ToolState = 'running' | 'done' | 'error' | 'cancelled'

export interface ToolView {
  readonly key: string
  readonly call: ToolCallId
  readonly name: string
  readonly arguments: string
  readonly status: ToolState
  readonly end: LiveTool['end']
  /** The latest progress line while it runs; empty once it is over. */
  readonly progress: string
  readonly result: string | null
  /** `result` is a page's preview of a longer output (`tool_preview_chars`): how long it is whole, and the
   *  stored `tool` row `sessions.message` reads whole. Null: `result` is all of it. */
  readonly cut: { readonly chars: number; readonly bytes: number; readonly message: MessageId } | null
  readonly edits?: readonly FileEdit[] | undefined
}

export interface UserRow {
  readonly kind: 'user'
  readonly widget?: string
  readonly key: RowKey
  /** Its message id (the request id its send carried), stored or not yet. */
  readonly id: MessageId
  readonly text: string
  readonly attachments: readonly AttachmentView[]
  /** Drawn at Enter; the server has not stored it yet (or this client has not read it back). */
  readonly pending: boolean
  /** Seconds since the epoch: stored, or when Enter was pressed; null when unknown. */
  readonly at: number | null
}

export interface AssistantRow {
  readonly kind: 'assistant'
  readonly key: RowKey
  readonly reasoning: string
  readonly text: string
  readonly tools: readonly ToolView[]
  readonly state: 'streaming' | 'stored' | 'unsaved'
  /** When it was stored (seconds since the epoch); null while it streams or when never stored. */
  readonly at: number | null
}

export interface TurnEndRow {
  readonly kind: 'turn-end'
  readonly key: RowKey
  /** Null for a stored failed turn read from a page (the wire names no turn there). */
  readonly turn: TurnId | null
  readonly outcome: TurnOutcome
  readonly error: string | null
  /** The live end's classified failure; null for a stored one (a page carries its words only). */
  readonly failure: TurnError | null
  /** When it ended (epoch seconds), when known. */
  readonly at: number | null
}

export interface NoticeRow {
  readonly kind: 'notice'
  readonly key: RowKey
  readonly origin: 'server' | 'client'
  readonly level: NoticeLevel
  readonly text: string
  /** A slash command's output: the command as typed (`/help`); null for any other notice. */
  readonly command: string | null
}

/** Stored messages are missing here; reading the page before `before` fills it. */
export interface GapRow {
  readonly kind: 'gap'
  readonly key: RowKey
  readonly before: MessageId
}

export type Row = UserRow | AssistantRow | TurnEndRow | NoticeRow | GapRow

/** Busy is the backend's live state and nothing else (T8). */
export interface Status {
  readonly running: boolean
  readonly turn: TurnId | null
  readonly request: RequestId | null
  readonly phase: TurnPhase | null
  readonly stopping: boolean
  readonly startedAt: number | null
}

/** The `before` to pass to `sessions.messages`; null: the newest page. */
export interface PageRequest {
  readonly before: MessageId | null
}

/** A page as it was asked for: its cursor and the reset generation the transcript was in then. */
export interface PageRead extends PageRequest {
  readonly generation: number
}

export interface Paging {
  /** Stored messages older than the oldest shown exist (or are not known not to). */
  readonly older: boolean
  /** The page to read next (a missing row, a gap, then older history); null when complete. */
  readonly next: PageRequest | null
}
